"""Offline CHUNITHM version badges. See docs/ChunithmLogos.md for asset sources."""
from pathlib import Path
import re
from unicodedata import normalize


LOGO_DIR = Path("static/assets/images/Chunithm/ConstantDisplay")
LOGOS = {
    "CN2027": "logo_cn_2027.png",
    "VERSE": "logo_verse.png",
    "XVERSE": "logo_xverse.png",
    "XVERSEX": "logo_xversex.png",
    "MATE": "logo_mate.png",
    "MATEPLUS": "logo_mate_plus.png",
}
CURRENT = {"cn": "CN2027", "jp": "MATEPLUS", "intl": "MATE"}
# Keep the original theme key for Japanese logos, including user-provided paths.
STYLE_KEYS = {"cn": "constant_logo_cn", "jp": "constant_logo_latest", "intl": "constant_logo_intl"}
DEFAULT_LOGOS = {STYLE_KEYS[region]: (LOGO_DIR / LOGOS[version]).as_posix()
                 for region, version in CURRENT.items()}


def version_key(region, version):
    if not version:
        return CURRENT[region]
    value = normalize("NFKC", str(version)).upper().replace("+", "PLUS")
    key = re.sub(r"[\s_-]+", "", value).removeprefix("CHUNITHM")
    # The mainland catalog uses the Japanese family name for the 2027 release.
    if region == "cn" and key in {"2027", "中二节奏2027", "XVERSE", "XVERSEX"}:
        return "CN2027"
    return key


def is_builtin_logo(path):
    if not path:
        return False
    path = Path(path)
    return (path.name in (*LOGOS.values(), "logo_latest_mate.png")
            and path.resolve().parent == LOGO_DIR.resolve())


def logo_path(region, version, assets):
    """Prefer a custom override, then the saved version. Never guess an unknown version."""
    if region not in STYLE_KEYS:
        return None
    custom = assets.get(STYLE_KEYS[region])
    if custom and not is_builtin_logo(custom):
        return Path(custom)
    filename = LOGOS.get(version_key(region, version))
    return LOGO_DIR / filename if filename else None
