"""Build-only platform and certificate selection for the pinned toolchain."""

import platform
import ssl
import sys


def platform_key():
    arch = platform.machine().lower()
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(arch, arch)
    return f"{'windows' if sys.platform == 'win32' else sys.platform}-{arch}"


def system_ssl_context():
    try:
        import truststore
    except ImportError:
        return ssl.create_default_context()
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
