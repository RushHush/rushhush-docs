#!/usr/bin/env python3
"""Validate the RushHush Plugin V2 package / registry contract.

What this script checks (see specs/plugin-package-and-registry.md):

1. Every JSON Schema under specs/schemas/ parses, resolves all local ``$ref`` and has
   compilable ``pattern`` expressions (plus ``jsonschema`` meta-schema validation when
   the optional ``jsonschema`` package is installed).
2. Every fixture under specs/fixtures/plugin-v2/<schema>/valid|invalid validates /
   fails as expected. The built-in stdlib validator always runs; when ``jsonschema``
   is installed the result must agree with it.
3. The signed sample package (specs/fixtures/plugin-v2/signed-package/) is consistent:
   hashes.json matches the files, the canonical signing input matches byte for byte and
   the Ed25519 signature verifies (pure-Python RFC 8032 reference implementation;
   cross-checked with ``cryptography`` when installed).
4. A reference implementation of the verification flow (spec section 4.5) passes a
   table of positive / negative test vectors and yields the documented error codes.
5. Phase 2B contracts (specs/plugin-bridge-sdk.md): the RushHushPluginBridge message
   schema and the channel ``roomPlugins`` schema have fixtures, every bridge method /
   event maps to exactly one permission of the docs#1 whitelist (or ``core``), the
   markdown catalog / theme table / error-code table cover the schema, and (when PyYAML
   is installed) ``specs/openapi.yaml`` RoomPlugin / Channel.roomPlugins /
   pluginTrustedKeys stay identical to the JSON Schemas.

Usage:
    python scripts/validate_plugin_specs.py                    # check (CI)
    python scripts/validate_plugin_specs.py --generate-fixtures  # rewrite derived fixtures

Only the Python standard library is required.
"""
from __future__ import annotations

import argparse
import base64
import copy
import datetime
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "specs" / "schemas"
FIXTURE_DIR = ROOT / "specs" / "fixtures" / "plugin-v2"
PACKAGE_DIR = FIXTURE_DIR / "signed-package"

SCHEMA_FILES = {
    "manifest-v2": "plugin-manifest-v2.schema.json",
    "manifest-v1": "plugin-manifest-v1.schema.json",
    "hashes": "plugin-hashes.schema.json",
    "signature": "plugin-signature.schema.json",
    "registry-index": "plugin-registry-index.schema.json",
    "bridge-message": "plugin-bridge-message.schema.json",
    "room-plugins": "plugin-room-plugins.schema.json",
}
SPECS_DIR = ROOT / "specs"
BRIDGE_DOC = SPECS_DIR / "plugin-bridge-sdk.md"

SIGNING_DOMAIN = b"RushHush-Plugin-Signature-v1\n"
TEST_KEY_SEED_PHRASE = b"rushhush-plugin-spec-test-key-DO-NOT-TRUST"

# Package limits (spec section 2.3)
MAX_PACKAGE_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_JSON_BYTES = 1024 * 1024
MAX_RATIO = 100
RATIO_FLOOR = 1024 * 1024


# --------------------------------------------------------------------------- #
# Strict JSON + canonical JSON (RFC 8785 subset)
# --------------------------------------------------------------------------- #
class SpecError(Exception):
    pass


def _no_dupes(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise SpecError(f"duplicate JSON key {k!r}")
        out[k] = v
    return out


def _bad_const(name):
    raise SpecError(f"non-finite number {name} is not allowed")


def _bad_float(text):
    raise SpecError(f"floating point number {text} is not allowed in plugin metadata")


def strict_loads(data: bytes | str, *, allow_float: bool = False) -> Any:
    """Parse JSON rejecting BOM, duplicate keys and NaN/Infinity (and floats unless allow_float)."""
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SpecError(f"invalid UTF-8: {exc}") from exc
    else:
        text = data
    if text.startswith("\ufeff"):
        raise SpecError("UTF-8 BOM is not allowed")
    try:
        return json.loads(
            text,
            object_pairs_hook=_no_dupes,
            parse_constant=_bad_const,
            parse_float=None if allow_float else _bad_float,
        )
    except json.JSONDecodeError as exc:
        raise SpecError(f"invalid JSON: {exc}") from exc


def load_json(path: Path, *, allow_float: bool = False) -> Any:
    return strict_loads(path.read_bytes(), allow_float=allow_float)


def _jcs_string(s: str) -> str:
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif o < 0x20:
            out.append("\\u%04x" % o)
        elif 0xD800 <= o <= 0xDFFF:
            raise SpecError("lone surrogate in string")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def canonicalize(value: Any) -> bytes:
    """RFC 8785 (JCS) restricted to integers: no floats, |n| <= 2**53-1."""

    def enc(v: Any) -> str:
        if v is None:
            return "null"
        if v is True:
            return "true"
        if v is False:
            return "false"
        if isinstance(v, int):
            if abs(v) > 2**53 - 1:
                raise SpecError("integer outside the I-JSON safe range")
            return str(v)
        if isinstance(v, float):
            raise SpecError("floating point numbers are not allowed in signed documents")
        if isinstance(v, str):
            return _jcs_string(v)
        if isinstance(v, list):
            return "[" + ",".join(enc(i) for i in v) + "]"
        if isinstance(v, dict):
            keys = sorted(v.keys(), key=lambda k: k.encode("utf-16-be"))
            return "{" + ",".join(_jcs_string(k) + ":" + enc(v[k]) for k in keys) + "}"
        raise SpecError(f"unsupported type {type(v)}")

    return enc(value).encode("utf-8")


# --------------------------------------------------------------------------- #
# Ed25519 (RFC 8032 section 6 reference algorithm, pure Python)
# --------------------------------------------------------------------------- #
_P = 2**255 - 19
_Q = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _inv(x: int) -> int:
    return pow(x, _P - 2, _P)


def _recover_x(y: int, sign: int):
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _add(P, Q):
    A = (P[1] - P[0]) * (Q[1] - Q[0]) % _P
    B = (P[1] + P[0]) * (Q[1] + Q[0]) % _P
    C = 2 * P[3] * Q[3] * _D % _P
    D = 2 * P[2] * Q[2] % _P
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _P, G * H % _P, F * G % _P, E * H % _P)


def _mul(s: int, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _equal(P, Q) -> bool:
    return (P[0] * Q[2] - Q[0] * P[2]) % _P == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _P == 0


def _compress(P) -> bytes:
    zinv = _inv(P[2])
    x, y = P[0] * zinv % _P, P[1] * zinv % _P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decompress(s: bytes):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _P)


def _sha512_modq(s: bytes) -> int:
    return int.from_bytes(hashlib.sha512(s).digest(), "little") % _Q


def _expand(seed: bytes):
    h = hashlib.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a, h[32:]


def ed25519_public_key(seed: bytes) -> bytes:
    a, _ = _expand(seed)
    return _compress(_mul(a, _G))


def ed25519_sign(seed: bytes, msg: bytes) -> bytes:
    a, prefix = _expand(seed)
    A = _compress(_mul(a, _G))
    r = _sha512_modq(prefix + msg)
    Rs = _compress(_mul(r, _G))
    h = _sha512_modq(Rs + A + msg)
    s = (r + h * a) % _Q
    return Rs + int.to_bytes(s, 32, "little")


def ed25519_verify(public: bytes, msg: bytes, signature: bytes) -> bool:
    """Strict verification: rejects malleable signatures (S >= L) and bad encodings."""
    if len(public) != 32 or len(signature) != 64:
        return False
    A = _decompress(public)
    if A is None:
        return False
    R = _decompress(signature[:32])
    if R is None:
        return False
    s = int.from_bytes(signature[32:], "little")
    if s >= _Q:
        return False
    h = _sha512_modq(signature[:32] + public + msg)
    return _equal(_mul(s, _G), _add(R, _mul(h, A)))


def key_id(public: bytes) -> str:
    return "sha256:" + hashlib.sha256(public).hexdigest()


# --------------------------------------------------------------------------- #
# Minimal JSON Schema (draft 2020-12 subset) validator
# --------------------------------------------------------------------------- #
_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")


def _compile(pattern: str):
    # Python '$' also matches before a trailing newline; ECMA-262 does not.
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        pattern = pattern[:-1] + r"\Z"
    return re.compile(pattern)


def _jeq(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(_jeq(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_jeq(a[k], b[k]) for k in a)
    return a == b


def _type_ok(inst: Any, t: str) -> bool:
    if t == "object":
        return isinstance(inst, dict)
    if t == "array":
        return isinstance(inst, list)
    if t == "string":
        return isinstance(inst, str)
    if t == "boolean":
        return isinstance(inst, bool)
    if t == "null":
        return inst is None
    if t == "integer":
        return (isinstance(inst, int) and not isinstance(inst, bool)) or (
            isinstance(inst, float) and inst.is_integer()
        )
    if t == "number":
        return isinstance(inst, (int, float)) and not isinstance(inst, bool)
    raise SpecError(f"unknown type {t}")


def _resolve(ref: str, root: dict) -> Any:
    if not ref.startswith("#/"):
        raise SpecError(f"only local $ref supported: {ref}")
    node: Any = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def validate(inst: Any, schema: Any, root: dict, path: str = "$") -> list[str]:
    if schema is True:
        return []
    if schema is False:
        return [f"{path}: schema is false"]
    errs: list[str] = []
    if "$ref" in schema:
        errs += validate(inst, _resolve(schema["$ref"], root), root, path)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(inst, t) for t in types):
            return errs + [f"{path}: expected type {types}"]
    if "const" in schema and not _jeq(inst, schema["const"]):
        errs.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and not any(_jeq(inst, e) for e in schema["enum"]):
        errs.append(f"{path}: {inst!r} not in enum {schema['enum']}")

    if isinstance(inst, str):
        if "minLength" in schema and len(inst) < schema["minLength"]:
            errs.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(inst) > schema["maxLength"]:
            errs.append(f"{path}: longer than {schema['maxLength']}")
        if "pattern" in schema and not _compile(schema["pattern"]).search(inst):
            errs.append(f"{path}: {inst!r} does not match {schema['pattern']}")
        if schema.get("format") == "date-time":
            ok = bool(_DATE_TIME.match(inst))
            if ok:
                try:
                    datetime.datetime.fromisoformat(inst.upper().replace("Z", "+00:00"))
                except ValueError:
                    ok = False
            if not ok:
                errs.append(f"{path}: invalid date-time {inst!r}")

    if isinstance(inst, (int, float)) and not isinstance(inst, bool):
        if "minimum" in schema and inst < schema["minimum"]:
            errs.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and inst > schema["maximum"]:
            errs.append(f"{path}: above maximum {schema['maximum']}")

    if isinstance(inst, list):
        if "minItems" in schema and len(inst) < schema["minItems"]:
            errs.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(inst) > schema["maxItems"]:
            errs.append(f"{path}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems"):
            seen = [json.dumps(i, sort_keys=True) for i in inst]
            if len(set(seen)) != len(seen):
                errs.append(f"{path}: items are not unique")
        if "items" in schema:
            for i, item in enumerate(inst):
                errs += validate(item, schema["items"], root, f"{path}[{i}]")

    if isinstance(inst, dict):
        if "minProperties" in schema and len(inst) < schema["minProperties"]:
            errs.append(f"{path}: fewer than {schema['minProperties']} properties")
        if "maxProperties" in schema and len(inst) > schema["maxProperties"]:
            errs.append(f"{path}: more than {schema['maxProperties']} properties")
        for req in schema.get("required", []):
            if req not in inst:
                errs.append(f"{path}: missing required property {req!r}")
        props = schema.get("properties", {})
        pats = schema.get("patternProperties", {})
        for key, val in inst.items():
            matched = False
            if key in props:
                matched = True
                errs += validate(val, props[key], root, f"{path}.{key}")
            for pat, sub in pats.items():
                if _compile(pat).search(key):
                    matched = True
                    errs += validate(val, sub, root, f"{path}.{key}")
            if not matched and "additionalProperties" in schema:
                ap = schema["additionalProperties"]
                if ap is False:
                    errs.append(f"{path}: additional property {key!r} not allowed")
                elif ap is not True:
                    errs += validate(val, ap, root, f"{path}.{key}")
        if "propertyNames" in schema:
            for key in inst:
                errs += validate(key, schema["propertyNames"], root, f"{path}<{key}>")

    if "allOf" in schema:
        for sub in schema["allOf"]:
            errs += validate(inst, sub, root, path)
    if "anyOf" in schema and not any(not validate(inst, s, root, path) for s in schema["anyOf"]):
        errs.append(f"{path}: does not match anyOf")
    if "oneOf" in schema and sum(1 for s in schema["oneOf"] if not validate(inst, s, root, path)) != 1:
        errs.append(f"{path}: does not match exactly one of oneOf")
    if "not" in schema and not validate(inst, schema["not"], root, path):
        errs.append(f"{path}: matches a forbidden 'not' schema")
    if "if" in schema:
        if not validate(inst, schema["if"], root, path):
            if "then" in schema:
                errs += validate(inst, schema["then"], root, path)
        elif "else" in schema:
            errs += validate(inst, schema["else"], root, path)
    return errs


def _walk(node: Any, visit) -> None:
    visit(node)
    if isinstance(node, dict):
        for v in node.values():
            _walk(v, visit)
    elif isinstance(node, list):
        for v in node:
            _walk(v, visit)


try:  # optional second opinion
    import jsonschema  # type: ignore
except Exception:  # pragma: no cover
    jsonschema = None


def schema_errors(name: str, inst: Any, schemas: dict) -> list[str]:
    errs = validate(inst, schemas[name], schemas[name])
    if jsonschema is not None:
        v = jsonschema.Draft202012Validator(schemas[name], format_checker=jsonschema.FormatChecker())
        ref_ok = not list(v.iter_errors(inst))
        if ref_ok != (not errs):
            raise SpecError(
                f"validator disagreement on {name}: builtin={errs or 'ok'} jsonschema="
                f"{[e.message for e in v.iter_errors(inst)] or 'ok'}"
            )
    return errs


# --------------------------------------------------------------------------- #
# Reference implementation of the package verification flow (spec section 4.5)
# --------------------------------------------------------------------------- #
class PluginError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def parse_semver(v: str):
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$", v)
    if not m:
        raise ValueError(v)
    pre = m.group(4)
    # a pre-release sorts before the release; compare pre-release identifiers per semver 2.0
    pre_key = (1,) if pre is None else (0, tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in pre.split(".")))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre_key)


def normalize_manifest(m: dict) -> dict:
    """V1 (apiVersion 1) -> V2 in-memory normalization (spec section 5)."""
    if m.get("apiVersion") != 1:
        return m
    n: dict[str, Any] = {
        "id": m["id"],
        "name": m["name"],
        "version": m["version"],
        "apiVersion": 2,
        "kind": "sidecar",
        "platforms": ["desktop"],
        "entrypoints": m["entrypoints"],
    }
    for key in ("capabilities", "permissions", "autoStart"):
        if key in m:
            n[key] = m[key]
    slots = m.get("uiSlots", [])
    n["ui"] = {"mode": "declarative", "slots": slots} if slots else {"mode": "none"}
    if "sha256" in m:
        n["x-legacy-sha256"] = m["sha256"]
    return n


_PATH_RE = _compile(
    r"^(?![A-Za-z]:)(?!/)(?!.*\\)(?!.*(?:^|/)\.\.?(?:/|$))(?!.*//)[^\u0000-\u001F]{1,240}$"
)


def verify_package(
    data: bytes,
    schemas: dict,
    *,
    host: str,
    host_version: str,
    trusted_keys: dict[str, bytes],
    revoked_keys: frozenset[str] = frozenset(),
    dev_mode: bool = False,
    target: str | None = None,
    index_entry: dict | None = None,
) -> dict:
    """Reference verifier. Raises PluginError(code); returns a result dict on success."""
    # 1. whole-file checks (registry installs)
    if len(data) > MAX_PACKAGE_BYTES:
        raise PluginError("PLUGIN_PACKAGE_TOO_LARGE", "package exceeds 128 MiB")
    if index_entry is not None:
        if hashlib.sha256(data).hexdigest() != index_entry["sha256"] or len(data) != index_entry["size"]:
            raise PluginError("PLUGIN_HASH_MISMATCH", "downloaded file differs from index.json")

    # 2. safe archive inspection (no extraction yet)
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PluginError("PLUGIN_PACKAGE_INVALID", str(exc)) from exc
    infos = zf.infolist()
    if len(infos) > MAX_ENTRIES:
        raise PluginError("PLUGIN_PACKAGE_TOO_LARGE", "too many entries")
    names: dict[str, zipfile.ZipInfo] = {}
    folded: set[str] = set()
    total = 0
    for info in infos:
        name = info.filename
        is_dir = name.endswith("/")
        bare = name[:-1] if is_dir else name
        if not _PATH_RE.search(bare):
            raise PluginError("PLUGIN_PACKAGE_UNSAFE_PATH", repr(name))
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise PluginError("PLUGIN_PACKAGE_UNSAFE_PATH", f"symlink {name!r}")
        if info.flag_bits & 0x1:
            raise PluginError("PLUGIN_PACKAGE_INVALID", "encrypted entry")
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise PluginError("PLUGIN_PACKAGE_INVALID", "unsupported compression method")
        key = bare.casefold()
        if key in folded:
            raise PluginError("PLUGIN_PACKAGE_UNSAFE_PATH", f"duplicate/case-colliding entry {name!r}")
        folded.add(key)
        if is_dir:
            continue
        names[bare] = info
        total += info.file_size
        if info.file_size > 256 * 1024 * 1024 or total > MAX_UNCOMPRESSED_BYTES:
            raise PluginError("PLUGIN_PACKAGE_TOO_LARGE", "uncompressed size limit")
        if info.file_size >= RATIO_FLOOR and info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
            raise PluginError("PLUGIN_PACKAGE_TOO_LARGE", f"compression ratio of {name!r}")
    for required in ("manifest.json", "hashes.json"):
        if required not in names:
            raise PluginError("PLUGIN_PACKAGE_INVALID", f"missing {required}")

    def read_json(name: str, code: str) -> Any:
        info = names[name]
        if info.file_size > MAX_JSON_BYTES:
            raise PluginError(code, f"{name} larger than 1 MiB")
        try:
            return strict_loads(zf.read(info))
        except SpecError as exc:
            raise PluginError(code, f"{name}: {exc}") from exc

    # 3. manifest
    manifest = read_json("manifest.json", "PLUGIN_MANIFEST_INVALID")
    api = manifest.get("apiVersion") if isinstance(manifest, dict) else None
    if api not in (1, 2):
        raise PluginError("PLUGIN_API_VERSION_UNSUPPORTED", f"apiVersion={api!r}")
    merrs = schema_errors("manifest-v2" if api == 2 else "manifest-v1", manifest, schemas)
    if merrs:
        raise PluginError("PLUGIN_MANIFEST_INVALID", "; ".join(merrs[:3]))
    nm = normalize_manifest(manifest)
    if nm["kind"] not in ("wasm", "web-extension", "sidecar"):
        raise PluginError("PLUGIN_MANIFEST_INVALID", "unknown kind")

    # 4. hashes.json
    hashes = read_json("hashes.json", "PLUGIN_HASHES_INVALID")
    herrs = schema_errors("hashes", hashes, schemas)
    if herrs:
        raise PluginError("PLUGIN_HASHES_INVALID", "; ".join(herrs[:3]))

    # 5. signature
    status = "unsigned"
    signer = None
    if "signature.json" not in names:
        if not dev_mode:
            raise PluginError("PLUGIN_SIGNATURE_MISSING")
    else:
        sig = read_json("signature.json", "PLUGIN_SIGNATURE_INVALID")
        serrs = schema_errors("signature", sig, schemas)
        if serrs:
            raise PluginError("PLUGIN_SIGNATURE_INVALID", "; ".join(serrs[:3]))
        pub = base64.b64decode(sig["publicKey"], validate=True)
        raw_sig = base64.b64decode(sig["signature"], validate=True)
        if len(pub) != 32 or len(raw_sig) != 64 or key_id(pub) != sig["keyId"]:
            raise PluginError("PLUGIN_SIGNATURE_INVALID", "keyId/publicKey mismatch or bad length")
        if sig["keyId"] in revoked_keys:
            raise PluginError("PLUGIN_SIGNATURE_KEY_REVOKED", sig["keyId"])
        trusted = sig["keyId"] in trusted_keys and trusted_keys[sig["keyId"]] == pub
        if not trusted and not dev_mode:
            raise PluginError("PLUGIN_SIGNATURE_UNTRUSTED_KEY", sig["keyId"])
        message = signing_message(manifest, hashes, sig["keyId"], sig["signedAt"])
        if not ed25519_verify(pub, message, raw_sig):
            raise PluginError("PLUGIN_SIGNATURE_INVALID", "Ed25519 verification failed")
        status = "verified" if trusted else "untrusted"
        signer = sig["keyId"]

    # 6. file set + digests
    expected = hashes["files"]
    actual = {n for n in names if n not in ("hashes.json", "signature.json")}
    if actual != set(expected):
        raise PluginError("PLUGIN_FILE_SET_MISMATCH", f"extra={sorted(actual - set(expected))} missing={sorted(set(expected) - actual)}")
    for name in sorted(expected):
        info = names[name]
        h = hashlib.sha256()
        size = 0
        with zf.open(info) as fh:
            while chunk := fh.read(65536):
                size += len(chunk)
                if size > expected[name]["size"]:
                    break
                h.update(chunk)
        if size != expected[name]["size"] or h.hexdigest() != expected[name]["sha256"]:
            raise PluginError("PLUGIN_HASH_MISMATCH", name)

    # 7. semantic checks
    if host not in nm["platforms"] or host in ("web", "mobile"):
        raise PluginError("PLUGIN_PLATFORM_UNSUPPORTED", f"host {host} not in {nm['platforms']}")
    min_key = {"desktop": "minDesktopVersion", "server": "minServerVersion"}.get(host)
    if min_key and min_key in nm and parse_semver(host_version) < parse_semver(nm[min_key]):
        raise PluginError("PLUGIN_VERSION_INCOMPATIBLE", f"{min_key}={nm[min_key]} > {host_version}")
    if nm["kind"] == "wasm":
        needed = [nm["entrypoint"]]
    elif nm["kind"] == "web-extension":
        needed = [nm["ui"]["entry"]]
    else:
        if target is None or target not in nm["entrypoints"]:
            raise PluginError("PLUGIN_PLATFORM_UNSUPPORTED", f"no sidecar entrypoint for {target}")
        needed = [nm["entrypoints"][target]]
    for rel in needed:
        if rel not in expected:
            raise PluginError("PLUGIN_MANIFEST_INVALID", f"entry {rel!r} is not a packaged file")
    if index_entry is not None:
        mismatches = [
            f
            for f in ("id", "version", "apiVersion", "kind")
            if index_entry.get(f) != manifest.get(f)
        ]
        if set(index_entry["platforms"]) != set(manifest["platforms"] if api == 2 else ["desktop"]):
            mismatches.append("platforms")
        if "permissions" in index_entry and set(index_entry["permissions"]) != set(manifest.get("permissions", [])):
            mismatches.append("permissions")
        if signer is not None and index_entry["keyId"] != signer:
            mismatches.append("keyId")
        if mismatches:
            raise PluginError("PLUGIN_INDEX_MISMATCH", ",".join(mismatches))
    return {"manifest": nm, "signatureStatus": status, "keyId": signer}


def signing_message(manifest: Any, hashes: Any, kid: str, signed_at: str) -> bytes:
    doc = {"hashes": hashes, "keyId": kid, "manifest": manifest, "signedAt": signed_at}
    return SIGNING_DOMAIN + canonicalize(doc)


def check_index_semantics(index: dict) -> list[str]:
    """Rules not expressible in JSON Schema (spec section 7.3)."""
    errs = []
    seen = set()
    for i, p in enumerate(index["plugins"]):
        key = (p["id"], p["version"])
        if key in seen:
            errs.append(f"plugins[{i}]: duplicate (id, version) {key}")
        seen.add(key)
        if p["kind"] == "web-extension" and p["platforms"] != ["desktop"]:
            errs.append(f"plugins[{i}]: web-extension must target desktop only")
        if p["kind"] == "sidecar" and "targets" not in p:
            errs.append(f"plugins[{i}]: sidecar entries must list targets")
        if p["kind"] != "sidecar" and "targets" in p:
            errs.append(f"plugins[{i}]: targets only valid for sidecar")
    return errs


def check_room_plugins_semantics(entries: list) -> list[str]:
    """Channel.roomPlugins rules not expressible in JSON Schema (plugin-bridge-sdk.md section 8.2)."""
    errs = []
    seen: set[str] = set()
    for i, p in enumerate(entries):
        if p["id"] in seen:
            errs.append(f"roomPlugins[{i}]: duplicate plugin id {p['id']!r}")
        seen.add(p["id"])
    return errs


SEMANTIC_CHECKS = {
    "registry-index": check_index_semantics,
    "room-plugins": check_room_plugins_semantics,
}


def build_package(src: Path, extra: dict[str, bytes] | None = None, drop: tuple[str, ...] = ()) -> bytes:
    """Deterministic (STORED, fixed timestamps, sorted) .rhplugin builder used by fixtures/tests."""
    files = {p.name: p.read_bytes() for p in src.iterdir() if p.is_file() and p.name in PACKAGE_MEMBERS}
    files.update(extra or {})
    for d in drop:
        files.pop(d, None)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.filename = name  # ZipInfo() rewrites os.sep; keep adversarial names verbatim
            zi.compress_type = zipfile.ZIP_STORED
            zi.create_system = 3  # Unix; default differs per OS and would change the bytes
            zi.external_attr = 0o100644 << 16
            zf.writestr(zi, files[name])
    return buf.getvalue()


PACKAGE_MEMBERS = {"manifest.json", "hashes.json", "signature.json", "plugin.wasm"}


# --------------------------------------------------------------------------- #
# Fixture generation (derived files only)
# --------------------------------------------------------------------------- #
def dump_json(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def test_key() -> tuple[bytes, bytes, str]:
    seed = hashlib.sha256(TEST_KEY_SEED_PHRASE).digest()
    pub = ed25519_public_key(seed)
    return seed, pub, key_id(pub)


def generate_fixtures() -> None:
    seed, pub, kid = test_key()
    manifest_bytes = (PACKAGE_DIR / "manifest.json").read_bytes()
    wasm_bytes = (PACKAGE_DIR / "plugin.wasm").read_bytes()
    manifest = strict_loads(manifest_bytes)
    hashes = {
        "schemaVersion": 1,
        "algorithm": "sha256",
        "files": {
            "manifest.json": {"sha256": hashlib.sha256(manifest_bytes).hexdigest(), "size": len(manifest_bytes)},
            "plugin.wasm": {"sha256": hashlib.sha256(wasm_bytes).hexdigest(), "size": len(wasm_bytes)},
        },
    }
    signed_at = "2026-12-23T12:00:00Z"
    message = signing_message(manifest, hashes, kid, signed_at)
    signature = {
        "schemaVersion": 1,
        "algorithm": "ed25519",
        "keyId": kid,
        "publicKey": base64.b64encode(pub).decode(),
        "signedAt": signed_at,
        "signature": base64.b64encode(ed25519_sign(seed, message)).decode(),
    }
    write_text(PACKAGE_DIR / "hashes.json", dump_json(hashes))
    write_text(PACKAGE_DIR / "signature.json", dump_json(signature))
    write_text(PACKAGE_DIR / "signing-input.json", message[len(SIGNING_DOMAIN):].decode("utf-8") + "\n")
    write_text(
        FIXTURE_DIR / "test-key.json",
        dump_json(
            {
                "_warning": "TEST ONLY. This key signs spec fixtures. Release builds MUST NOT trust it.",
                "seedPhrase": TEST_KEY_SEED_PHRASE.decode(),
                "seedHex": seed.hex(),
                "publicKey": base64.b64encode(pub).decode(),
                "keyId": kid,
            }
        ),
    )
    pkg = build_package(PACKAGE_DIR)
    sample = FIXTURE_DIR / "registry-index" / "valid" / "official-sample.json"
    idx = load_json(sample)
    for entry in idx["plugins"]:
        entry["keyId"] = kid
        if entry["id"] == manifest["id"]:
            entry.update(sha256=hashlib.sha256(pkg).hexdigest(), size=len(pkg))
    idx["signingKeys"] = [
        {"keyId": kid, "publicKey": base64.b64encode(pub).decode(), "name": "RushHush spec test key (TEST ONLY)", "status": "active"}
    ]
    write_text(sample, dump_json(idx))
    print("fixtures regenerated; package sha256 =", hashlib.sha256(pkg).hexdigest(), "size =", len(pkg))


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL:", msg)


def load_schemas() -> dict:
    schemas = {}
    for name, fname in SCHEMA_FILES.items():
        path = SCHEMA_DIR / fname
        try:
            schemas[name] = load_json(path)
        except (SpecError, OSError) as exc:
            fail(f"{path.name}: {exc}")
    return schemas


def check_schemas(schemas: dict) -> None:
    for name, schema in schemas.items():
        fname = SCHEMA_FILES[name]
        for key in ("$schema", "$id", "title", "type"):
            if key not in schema:
                fail(f"{fname}: missing {key}")
        if not schema.get("$id", "").endswith("/" + fname):
            fail(f"{fname}: $id must end with the file name")

        def visit(node: Any, _name=fname, _schema=schema) -> None:
            if not isinstance(node, dict):
                return
            if "$ref" in node:
                try:
                    _resolve(node["$ref"], _schema)
                except Exception:
                    fail(f"{_name}: unresolved $ref {node['$ref']}")
            if isinstance(node.get("pattern"), str):
                try:
                    _compile(node["pattern"])
                except re.error as exc:
                    fail(f"{_name}: bad pattern {node['pattern']!r}: {exc}")

        _walk(schema, visit)
        if jsonschema is not None:
            try:
                jsonschema.Draft202012Validator.check_schema(schema)
            except Exception as exc:  # noqa: BLE001
                fail(f"{fname}: jsonschema meta-validation: {exc}")
    print(f"OK: {len(schemas)} schemas parse and resolve")


def check_fixtures(schemas: dict) -> None:
    count = 0
    for name in SCHEMA_FILES:
        base = FIXTURE_DIR / name
        for kind in ("valid", "invalid", "invalid-semantic"):
            for path in sorted((base / kind).glob("*.json")):
                rel = path.relative_to(ROOT).as_posix()
                try:
                    inst = load_json(path, allow_float=(name == "bridge-message"))
                    errs = schema_errors(name, inst, schemas)
                except SpecError as exc:
                    if kind == "invalid":
                        count += 1
                        continue
                    fail(f"{rel}: {exc}")
                    continue
                count += 1
                if kind == "valid" and errs:
                    fail(f"{rel} should be valid: {errs[:3]}")
                elif kind == "invalid" and not errs:
                    fail(f"{rel} should be INVALID but validated")
                elif kind in ("valid", "invalid-semantic") and name in SEMANTIC_CHECKS and not errs:
                    sem = SEMANTIC_CHECKS[name](inst)
                    if kind == "valid" and sem:
                        fail(f"{rel}: semantic errors {sem}")
                    if kind == "invalid-semantic" and not sem:
                        fail(f"{rel} should violate {name} semantics")
                elif kind == "invalid-semantic" and errs:
                    fail(f"{rel} is meant to pass the schema: {errs[:3]}")
    print(f"OK: {count} fixtures checked")


def check_signed_package(schemas: dict) -> None:
    seed, pub, kid = test_key()
    try:
        manifest = load_json(PACKAGE_DIR / "manifest.json")
        hashes = load_json(PACKAGE_DIR / "hashes.json")
        sig = load_json(PACKAGE_DIR / "signature.json")
        tk = load_json(FIXTURE_DIR / "test-key.json")
    except (SpecError, OSError) as exc:
        fail(f"signed-package: {exc}")
        return
    for name, inst in (("manifest-v2", manifest), ("hashes", hashes), ("signature", sig)):
        errs = schema_errors(name, inst, schemas)
        if errs:
            fail(f"signed-package {name}: {errs[:3]}")
    if tk.get("publicKey") != base64.b64encode(pub).decode() or tk.get("keyId") != kid:
        fail("test-key.json does not match the derived test key (run --generate-fixtures)")
    for name, meta in hashes["files"].items():
        data = (PACKAGE_DIR / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != meta["sha256"] or len(data) != meta["size"]:
            fail(f"hashes.json entry {name} is stale (run --generate-fixtures)")
    message = signing_message(manifest, hashes, sig["keyId"], sig["signedAt"])
    expected_input = (PACKAGE_DIR / "signing-input.json").read_bytes()
    if message[len(SIGNING_DOMAIN):] + b"\n" != expected_input:
        fail("signing-input.json differs from the canonical signing document")
    raw_pub = base64.b64decode(sig["publicKey"])
    if not ed25519_verify(raw_pub, message, base64.b64decode(sig["signature"])):
        fail("signature.json does not verify")
    if sig["keyId"] != key_id(raw_pub):
        fail("signature.json keyId is not the SHA-256 fingerprint of publicKey")
    try:  # optional cross-check with a production-grade implementation
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(raw_pub).verify(base64.b64decode(sig["signature"]), message)
        if Ed25519PrivateKey.from_private_bytes(seed).sign(message) != base64.b64decode(sig["signature"]):
            fail("cryptography and the reference signer disagree")
        print("OK: signed package verified (also cross-checked with 'cryptography')")
    except ImportError:
        print("OK: signed package verified (pure-Python Ed25519)")
    except Exception as exc:  # noqa: BLE001
        fail(f"cryptography cross-check failed: {exc}")


def check_canonicalization() -> None:
    cases = [
        ({"b": 1, "a": [True, None, "x"]}, b'{"a":[true,null,"x"],"b":1}'),
        ({"é": 1, "z": 2, "\U0001F600": 3, "\uFB01": 4}, '{"z":2,"é":1,"\U0001F600":3,"\uFB01":4}'.encode()),  # UTF-16 order: U+1F600 (D83D..) < U+FB01
        ({"s": 'q"\\/\n\u0001\u007f'}, b'{"s":"q\\"\\\\/\\n\\u0001\x7f"}'),
        ({"n": [0, -7, 9007199254740991]}, b'{"n":[0,-7,9007199254740991]}'),
    ]
    for value, want in cases:
        got = canonicalize(value)
        if got != want:
            fail(f"canonicalize({value!r}) = {got!r}, want {want!r}")
    for bad in ({"f": 1.5}, {"big": 2**60}):
        try:
            canonicalize(bad)
            fail(f"canonicalize({bad!r}) should be rejected")
        except SpecError:
            pass
    for text in ('{"a":1,"a":2}', "\ufeff{}", '{"x":NaN}', '{"x":1.0}', '{"x":1e2}'):
        try:
            strict_loads(text)
            fail(f"strict_loads({text!r}) should be rejected")
        except SpecError:
            pass
    print("OK: canonical JSON vectors")


def check_v1_normalization(schemas: dict) -> None:
    path = FIXTURE_DIR / "manifest-v1" / "valid" / "rushhush.easytier.json"
    v1 = load_json(path)
    n = normalize_manifest(v1)
    errs = schema_errors("manifest-v2", n, schemas)
    if errs:
        fail(f"normalized V1 easytier manifest must satisfy the V2 schema: {errs[:3]}")
    want = {"apiVersion": 2, "kind": "sidecar", "platforms": ["desktop"], "ui": {"mode": "declarative", "slots": v1["uiSlots"]}}
    for k, v in want.items():
        if n.get(k) != v:
            fail(f"V1 normalization: {k} = {n.get(k)!r}, want {v!r}")
    if n.get("x-legacy-sha256") != v1.get("sha256") or n["entrypoints"] != v1["entrypoints"]:
        fail("V1 normalization lost sha256/entrypoints")
    minimal = {"id": "legacy.tool", "name": "L", "version": "1.0", "apiVersion": 1, "entrypoints": {"linux-x86_64": "t"}}
    if schema_errors("manifest-v1", minimal, schemas):
        fail("minimal V1 manifest (no kind, free-form version) must stay valid")
    if normalize_manifest(minimal)["ui"] != {"mode": "none"} or normalize_manifest(minimal)["kind"] != "sidecar":
        fail("minimal V1 normalization defaults wrong")
    print("OK: V1 -> V2 normalization")


def check_verifier(schemas: dict) -> None:
    seed, pub, kid = test_key()
    good = build_package(PACKAGE_DIR)
    trusted = {kid: pub}
    base = dict(host="desktop", host_version="0.2.0", trusted_keys=trusted)
    idx = load_json(FIXTURE_DIR / "registry-index" / "valid" / "official-sample.json")
    entry = next(p for p in idx["plugins"] if p["id"] == "community.room-bot")

    def expect(label: str, data: bytes, code: str | None, **over) -> None:
        kwargs = {**base, **over}
        try:
            res = verify_package(data, schemas, **kwargs)
        except PluginError as exc:
            if exc.code != code:
                fail(f"verifier[{label}]: got {exc.code} ({exc}), want {code}")
            return
        if code is not None:
            fail(f"verifier[{label}]: accepted, want {code}")
        elif label == "valid" and res["signatureStatus"] != "verified":
            fail("verifier[valid]: expected signatureStatus=verified")

    expect("valid", good, None)
    expect("valid+index", good, None, index_entry=entry)
    expect("valid-server-host", good, None, host="server", host_version="0.2.0")
    expect("tampered-payload", build_package(PACKAGE_DIR, extra={"plugin.wasm": b"\x00asm\x01\x00\x00\x00\x00"}), "PLUGIN_HASH_MISMATCH")
    expect("extra-file", build_package(PACKAGE_DIR, extra={"evil.bin": b"x"}), "PLUGIN_FILE_SET_MISMATCH")
    expect("missing-file", build_package(PACKAGE_DIR, drop=("plugin.wasm",)), "PLUGIN_FILE_SET_MISMATCH")
    tampered_manifest = (PACKAGE_DIR / "manifest.json").read_bytes().replace(b'"0.1.0"', b'"9.9.9"', 1)
    expect("tampered-manifest", build_package(PACKAGE_DIR, extra={"manifest.json": tampered_manifest}), "PLUGIN_SIGNATURE_INVALID")
    expect("unsigned", build_package(PACKAGE_DIR, drop=("signature.json",)), "PLUGIN_SIGNATURE_MISSING")
    res = verify_package(build_package(PACKAGE_DIR, drop=("signature.json",)), schemas, **{**base, "dev_mode": True})
    if res["signatureStatus"] != "unsigned":
        fail("dev-mode unsigned package must report signatureStatus=unsigned")
    expect("untrusted-key", good, "PLUGIN_SIGNATURE_UNTRUSTED_KEY", trusted_keys={})
    res = verify_package(good, schemas, **{**base, "trusted_keys": {}, "dev_mode": True})
    if res["signatureStatus"] != "untrusted":
        fail("dev-mode untrusted key must report signatureStatus=untrusted")
    expect("revoked-key", good, "PLUGIN_SIGNATURE_KEY_REVOKED", revoked_keys=frozenset({kid}))
    expect("revoked-key-dev", good, "PLUGIN_SIGNATURE_KEY_REVOKED", revoked_keys=frozenset({kid}), dev_mode=True)
    sig = load_json(PACKAGE_DIR / "signature.json")
    raw = bytearray(base64.b64decode(sig["signature"]))
    s = int.from_bytes(raw[32:], "little") + _Q  # malleated: S + L still fits in 32 bytes
    raw[32:] = s.to_bytes(32, "little")
    malleated = dict(sig, signature=base64.b64encode(bytes(raw)).decode())
    expect("malleable-signature", build_package(PACKAGE_DIR, extra={"signature.json": dump_json(malleated).encode()}), "PLUGIN_SIGNATURE_INVALID")
    mismatch_key = dict(sig, keyId="sha256:" + "0" * 64)
    expect("keyid-mismatch", build_package(PACKAGE_DIR, extra={"signature.json": dump_json(mismatch_key).encode()}), "PLUGIN_SIGNATURE_INVALID")
    expect("zip-slip", build_package(PACKAGE_DIR, extra={"../evil.txt": b"x"}), "PLUGIN_PACKAGE_UNSAFE_PATH")
    expect("absolute-path", build_package(PACKAGE_DIR, extra={"/etc/passwd": b"x"}), "PLUGIN_PACKAGE_UNSAFE_PATH")
    if os.sep == "/":  # zipfile itself rewrites '\\' to '/' on Windows, so the vector is POSIX-only
        expect("backslash-path", build_package(PACKAGE_DIR, extra={"a\\b.txt": b"x"}), "PLUGIN_PACKAGE_UNSAFE_PATH")
    expect("not-a-zip", b"PK nope", "PLUGIN_PACKAGE_INVALID")
    expect("no-manifest", build_package(PACKAGE_DIR, drop=("manifest.json",)), "PLUGIN_PACKAGE_INVALID")
    expect("web-host", good, "PLUGIN_PLATFORM_UNSUPPORTED", host="web")
    expect("host-too-old", good, "PLUGIN_VERSION_INCOMPATIBLE", host_version="0.1.9")
    bad_entry = dict(entry, sha256="0" * 64)
    expect("index-sha-mismatch", good, "PLUGIN_HASH_MISMATCH", index_entry=bad_entry)
    expect("index-id-mismatch", good, "PLUGIN_INDEX_MISMATCH", index_entry=dict(entry, id="community.other"))
    expect("index-perm-mismatch", good, "PLUGIN_INDEX_MISMATCH", index_entry=dict(entry, permissions=["net.http"]))
    v3 = (PACKAGE_DIR / "manifest.json").read_bytes().replace(b'"apiVersion": 2', b'"apiVersion": 3', 1)
    v2f = (PACKAGE_DIR / "manifest.json").read_bytes().replace(b'"apiVersion": 2', b'"apiVersion": 2.0', 1)
    expect("float-in-manifest", build_package(PACKAGE_DIR, extra={"manifest.json": v2f}), "PLUGIN_MANIFEST_INVALID")
    expect("api-version-3", build_package(PACKAGE_DIR, extra={"manifest.json": v3}), "PLUGIN_API_VERSION_UNSUPPORTED")
    print("OK: verifier vectors")


def check_bridge_contract(schemas: dict) -> None:
    """Phase 2B: permission mapping, markdown catalog and error-code coverage."""
    bridge = schemas["bridge-message"]
    perms = set(schemas["manifest-v2"]["properties"]["permissions"]["items"]["enum"])
    method_map = bridge.get("x-rushhush-method-permissions", {})
    event_map = bridge.get("x-rushhush-event-permissions", {})
    unexposed = set(bridge.get("x-rushhush-unexposed-permissions", []))
    methods = bridge["$defs"]["request"]["properties"]["method"]["enum"]
    events = bridge["$defs"]["event"]["properties"]["event"]["enum"]
    if set(methods) != set(method_map):
        fail(f"bridge: method enum and x-rushhush-method-permissions differ: {sorted(set(methods) ^ set(method_map))}")
    if set(events) != set(event_map):
        fail(f"bridge: event enum and x-rushhush-event-permissions differ: {sorted(set(events) ^ set(event_map))}")
    for name, perm in {**method_map, **event_map}.items():
        if perm != "core" and perm not in perms:
            fail(f"bridge: {name} maps to {perm!r}, which is not in the docs#1 permission whitelist")
        if perm in unexposed:
            fail(f"bridge: {name} maps to sidecar-only permission {perm!r}")
    exposed = set(bridge["$defs"]["permission"]["enum"])
    if exposed | unexposed != perms or exposed & unexposed:
        fail(f"bridge: exposed {sorted(exposed)} + unexposed {sorted(unexposed)} must partition the whitelist {sorted(perms)}")
    for perm in sorted(exposed):
        if perm not in method_map.values():
            fail(f"bridge: permission {perm!r} has no bridge method")
    room_perms = set(schemas["room-plugins"]["$defs"]["roomPlugin"]["properties"]["permissions"]["items"]["enum"])
    if room_perms != exposed:
        fail(f"roomPlugins permissions {sorted(room_perms)} must equal the bridge-exposed set {sorted(exposed)}")
    slots = schemas["manifest-v2"]["properties"]["ui"]["properties"]["slots"]["items"]["enum"]
    if bridge["$defs"]["slot"]["enum"] != slots:
        fail("bridge: slot enum must equal manifest ui.slots enum")
    pid = schemas["manifest-v2"]["$defs"]["pluginId"]["pattern"]
    if schemas["room-plugins"]["$defs"]["roomPlugin"]["properties"]["id"]["pattern"] != pid:
        fail("roomPlugins id pattern must equal the manifest v2 pluginId pattern")
    if schemas["room-plugins"]["$defs"]["roomPlugin"]["properties"]["version"]["pattern"] != schemas["manifest-v2"]["$defs"]["semver"]["pattern"]:
        fail("roomPlugins version pattern must equal the manifest v2 semver pattern")

    try:
        doc = BRIDGE_DOC.read_text(encoding="utf-8")
        codes_doc = (SPECS_DIR / "error-codes.md").read_text(encoding="utf-8")
    except OSError as exc:
        fail(f"bridge docs: {exc}")
        return
    for name in list(methods) + list(events):
        if f"`{name}`" not in doc:
            fail(f"plugin-bridge-sdk.md does not document `{name}`")
    for var in bridge["$defs"]["themeVariables"]["required"]:
        if f"`{var}`" not in doc:
            fail(f"plugin-bridge-sdk.md theme table is missing `{var}`")
    for reason in bridge["$defs"]["data.bridge.closing"]["properties"]["reason"]["enum"]:
        if f"`{reason}`" not in doc:
            fail(f"plugin-bridge-sdk.md does not document bridge.closing reason `{reason}`")
    defined = set(re.findall(r"^\| `([A-Z][A-Z0-9_]+)` \|", codes_doc, re.M))
    for code in sorted(set(re.findall(r"\bPLUGIN_[A-Z0-9_]*[A-Z0-9]\b", doc))):
        if code not in defined:
            fail(f"plugin-bridge-sdk.md uses {code}, which is not defined in error-codes.md")
    for code in sorted(c for c in defined if c.startswith(("PLUGIN_BRIDGE_", "PLUGIN_ROOM_"))):
        if code not in doc:
            fail(f"error-codes.md defines {code}, but plugin-bridge-sdk.md never specifies it")
    # Exercise response-result $defs (e.g. hostContextResult) so they stay schema-valid.
    sample_theme = load_json(FIXTURE_DIR / "bridge-message" / "valid" / "event-theme-changed.json")["data"]
    sample_ctx = {
        "bridgeVersion": 1,
        "plugin": {"id": "community.soundboard", "version": "0.1.0", "name": "Soundboard"},
        "grantedPermissions": ["voice.state", "storage.kv"],
        "launch": {"source": "roomPlugin", "slot": "StandaloneWindow"},
        "host": {"app": "rushhush-desktop", "version": "0.2.0", "os": "windows"},
        "locale": "zh-CN",
        "theme": sample_theme,
    }
    ctx_errs = validate(sample_ctx, bridge["$defs"]["hostContextResult"], bridge)
    if ctx_errs:
        fail(f"bridge: sample HostContext failed hostContextResult schema: {ctx_errs[:3]}")
    for sample_clip_res in (
        {"accepted": True, "durationMs": 250},
        {"accepted": False, "durationMs": 0, "cooldownMs": 1200},
    ):
        clip_errs = validate(sample_clip_res, bridge["$defs"]["voicePlayClipResult"], bridge)
        if clip_errs:
            fail(f"bridge: sample voicePlayClipResult failed schema: {clip_errs[:3]}")
    print(f"OK: bridge contract ({len(methods)} methods, {len(events)} events, {len(exposed)} exposed permissions)")


def check_openapi_alignment(schemas: dict) -> None:
    """specs/openapi.yaml must mirror the roomPlugins / trusted-key JSON Schemas (needs PyYAML)."""
    try:
        import yaml  # type: ignore
    except ImportError:
        print("SKIP: OpenAPI alignment (PyYAML not installed)")
        return
    try:
        api = yaml.safe_load((SPECS_DIR / "openapi.yaml").read_text(encoding="utf-8"))
        comp = api["components"]["schemas"]
    except Exception as exc:  # noqa: BLE001
        fail(f"openapi.yaml: {exc}")
        return
    room = schemas["room-plugins"]
    js = room["$defs"]["roomPlugin"]
    rp = comp.get("RoomPlugin")
    if not isinstance(rp, dict):
        fail("openapi.yaml: components.schemas.RoomPlugin is missing")
        return
    if set(rp.get("properties", {})) != set(js["properties"]):
        fail(f"openapi RoomPlugin properties differ: {sorted(set(rp.get('properties', {})) ^ set(js['properties']))}")
    if set(rp.get("required", [])) != set(js["required"]):
        fail("openapi RoomPlugin.required differs from the JSON Schema")
    if rp.get("additionalProperties") is not False:
        fail("openapi RoomPlugin must set additionalProperties: false")
    if rp.get("properties", {}).get("kind", {}).get("enum") != [js["properties"]["kind"]["const"]]:
        fail("openapi RoomPlugin.kind must be enum [web-extension]")
    for key, sub in js["properties"].items():
        osub = rp.get("properties", {}).get(key, {})
        for kw in ("pattern", "maxLength", "minimum", "maximum", "maxItems", "uniqueItems"):
            if sub.get(kw) != osub.get(kw):
                fail(f"openapi RoomPlugin.{key}.{kw} = {osub.get(kw)!r}, JSON Schema has {sub.get(kw)!r}")
    oper = rp.get("properties", {}).get("permissions", {}).get("items", {}).get("enum")
    if oper != js["properties"]["permissions"]["items"]["enum"]:
        fail("openapi RoomPlugin.permissions enum differs from the JSON Schema")
    dep = rp.get("dependentRequired", {}).get("downloadUrl")
    if set(dep or []) != {"sha256", "size"}:
        fail("openapi RoomPlugin.dependentRequired.downloadUrl must require ['sha256', 'size']")
    for owner in ("Channel", "CreateChannelRequest", "UpdateChannelRequest"):
        prop = comp.get(owner, {}).get("properties", {}).get("roomPlugins")
        if not prop:
            fail(f"openapi {owner}.roomPlugins is missing")
            continue
        if prop.get("items", {}).get("$ref") != "#/components/schemas/RoomPlugin" or prop.get("maxItems") != room["maxItems"]:
            fail(f"openapi {owner}.roomPlugins must be an array of RoomPlugin with maxItems {room['maxItems']}")
    key_pat = schemas["registry-index"]["properties"]["signingKeys"]["items"]["properties"]["publicKey"]["pattern"]
    for owner in ("ServerInfo", "ServerSettings"):
        props = comp.get(owner, {}).get("properties", {})
        if props.get("pluginTrustedKeys", {}).get("items", {}).get("pattern") != key_pat:
            fail(f"openapi {owner}.pluginTrustedKeys items must use the Ed25519 publicKey pattern {key_pat}")
        if "pluginRegistryUrl" not in props:
            fail(f"openapi {owner}.pluginRegistryUrl is missing")
    print("OK: openapi.yaml RoomPlugin / roomPlugins / pluginTrustedKeys aligned with JSON Schemas")


def check_readme_links() -> None:
    for readme in ("README.md", "README.en.md"):
        text = (ROOT / readme).read_text(encoding="utf-8")
        for doc in ("plugin-package-and-registry.md", "plugin-bridge-sdk.md"):
            if doc not in text:
                fail(f"{readme} must link specs/{doc}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--generate-fixtures", action="store_true", help="rewrite derived fixtures (hashes, signature, signing input, index sample)")
    args = ap.parse_args()
    if args.generate_fixtures:
        generate_fixtures()
    schemas = load_schemas()
    if len(schemas) == len(SCHEMA_FILES):
        check_schemas(schemas)
        check_fixtures(schemas)
        check_canonicalization()
        check_signed_package(schemas)
        check_v1_normalization(schemas)
        check_verifier(schemas)
        check_bridge_contract(schemas)
        check_openapi_alignment(schemas)
    check_readme_links()
    print("jsonschema cross-check:", "enabled" if jsonschema is not None else "not installed (builtin validator only)")
    if failures:
        print(f"\n{len(failures)} failure(s)")
        return 1
    print("\nAll plugin V2 spec checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
