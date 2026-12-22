"""RSA release signatures using PyCryptodome and Windows DPAPI key storage."""
import argparse
import base64
from pathlib import Path
import os
import subprocess

from Cryptodome.Hash import SHA256
from Cryptodome.PublicKey import RSA
from Cryptodome.Signature import pkcs1_15

from . import portable_update as protocol


def default_key():
    return Path.home() / ".codex/credentials/opensmash-lite-release.dpapi"


def dpapi(data, protect):
    if os.name != "nt":
        raise RuntimeError("DPAPI release keys require the Windows account that created the key")
    operation = "Protect" if protect else "Unprotect"
    script = ("Add-Type -AssemblyName System.Security; "
              "$b=[Convert]::FromBase64String([Console]::In.ReadToEnd()); "
              f"$r=[Security.Cryptography.ProtectedData]::{operation}($b,$null,"
              "[Security.Cryptography.DataProtectionScope]::CurrentUser); "
              "[Console]::Write([Convert]::ToBase64String($r))")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                            input=base64.b64encode(data), capture_output=True, check=True)
    return base64.b64decode(result.stdout, validate=True)


def initialize(path):
    path = path.resolve()
    root = Path(__file__).resolve().parents[2]
    if path.is_relative_to(root):
        raise ValueError("Release private key must be stored outside the repository")
    if path.exists():
        raise FileExistsError("Release key already exists, never overwrite it")
    source = Path(protocol.__file__)
    text = source.read_text(encoding="utf-8")
    marker = 'PUBLIC_KEY = ""  # Filled by the release-key initialization command, public material only.'
    if marker not in text:
        raise ValueError("Public key is already pinned, review key rotation explicitly")
    key = RSA.generate(3072)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as output:
        output.write(dpapi(key.export_key(format="DER", pkcs=8), True))
    public = key.public_key().export_key().decode("ascii")
    source.write_text(text.replace(marker, "PUBLIC_KEY = " + repr(public)), encoding="utf-8")
    return key.public_key().fingerprint() if hasattr(key, "fingerprint") else SHA256.new(key.public_key().export_key(format="DER")).hexdigest()


def sign(raw, path=None):
    key = RSA.import_key(dpapi((path or default_key()).read_bytes(), False))
    signature = base64.b64encode(pkcs1_15.new(key).sign(SHA256.new(raw)))
    protocol.signed_manifest(raw, signature, True)
    return signature


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("initialize", "sign", "verify"))
    parser.add_argument("--key", type=Path, default=default_key())
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if args.action == "initialize":
        print("Public key fingerprint", initialize(args.key))
    elif args.manifest is None:
        parser.error("--manifest is required")
    elif args.action == "sign":
        args.manifest.with_name(protocol.SIGNATURE).write_bytes(sign(args.manifest.read_bytes(), args.key))
    else:
        protocol.signed_manifest(args.manifest.read_bytes(), args.manifest.with_name(protocol.SIGNATURE).read_bytes(), True)
        print("Release signature verified")


if __name__ == "__main__":
    main()
