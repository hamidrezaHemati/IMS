"""Company-specific branding loader and CSS theme variable generator."""

from pathlib import Path
import os
import re
import yaml

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULT_PRIMARY = "#14B45A"
DEFAULT_SECONDARY = "#FFC846"

_LOGO_MIME_BY_EXT = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}


def _parse_hex(hex_color: str, fallback: str) -> str:
    cleaned = (hex_color or "").strip()
    if _HEX_COLOR_RE.match(cleaned):
        return cleaned.upper()
    return fallback.upper()


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _mix_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], weight_c2: float) -> str:
    w = max(0.0, min(1.0, weight_c2))
    r = round(c1[0] * (1.0 - w) + c2[0] * w)
    g = round(c1[1] * (1.0 - w) + c2[1] * w)
    b = round(c1[2] * (1.0 - w) + c2[2] * w)
    return f"#{r:02X}{g:02X}{b:02X}"


def _derive_primary_palette(primary_hex: str, overrides: dict) -> dict[str, str]:
    primary = _parse_hex(primary_hex, DEFAULT_PRIMARY)
    r, g, b = _hex_to_rgb(primary)
    if primary == DEFAULT_PRIMARY.upper():
        defaults = {
            "primary": "#14B45A",
            "primary_hover": "#0F9449",
            "primary_dark": "#0B7439",
            "primary_soft": "#ECFDF3",
            "primary_border": "#B7EED0",
        }
    else:
        defaults = {
            "primary": primary,
            "primary_hover": _mix_rgb((r, g, b), (0, 0, 0), 0.16),
            "primary_dark": _mix_rgb((r, g, b), (0, 0, 0), 0.34),
            "primary_soft": _mix_rgb((r, g, b), (255, 255, 255), 0.91),
            "primary_border": _mix_rgb((r, g, b), (255, 255, 255), 0.72),
        }

    return {
        key: _parse_hex(overrides.get(key, ""), val)
        for key, val in defaults.items()
    } | {"focus_ring": f"rgba({r}, {g}, {b}, 0.2)"}


def _derive_secondary_palette(secondary_hex: str, overrides: dict) -> dict[str, str]:
    secondary = _parse_hex(secondary_hex, DEFAULT_SECONDARY)
    r, g, b = _hex_to_rgb(secondary)
    if secondary == DEFAULT_SECONDARY.upper():
        defaults = {
            "secondary": "#FFC846",
            "secondary_hover": "#EAB22E",
            "secondary_ink": "#7A5200",
            "secondary_soft": "#FFF9E6",
            "secondary_border": "#FFE299",
        }
    else:
        defaults = {
            "secondary": secondary,
            "secondary_hover": _mix_rgb((r, g, b), (0, 0, 0), 0.12),
            "secondary_ink": _mix_rgb((r, g, b), (0, 0, 0), 0.54),
            "secondary_soft": _mix_rgb((r, g, b), (255, 255, 255), 0.90),
            "secondary_border": _mix_rgb((r, g, b), (255, 255, 255), 0.65),
        }

    return {
        key: _parse_hex(overrides.get(key, ""), val)
        for key, val in defaults.items()
    }


def _resolve_logo_file(brand_dir: Path | None, explicit_logo: str | None) -> Path | None:
    if explicit_logo:
        candidate = Path(explicit_logo)
        if not candidate.is_absolute() and brand_dir is not None:
            candidate = brand_dir / candidate
        if candidate.is_file() and candidate.suffix.lower() in _LOGO_MIME_BY_EXT:
            return candidate.resolve()

    if brand_dir and brand_dir.is_dir():
        for ext in (".svg", ".png", ".jpg", ".jpeg", ".webp"):
            candidate = brand_dir / f"logo{ext}"
            if candidate.is_file():
                return candidate.resolve()
    return None


def load_brand_config(test_config: dict | None = None) -> dict:
    """Load company branding from optional brand.yaml and IMS_BRAND_* env vars."""
    raw_dir = (test_config or {}).get("BRAND_DIR") or os.environ.get("IMS_BRAND_DIR", "")
    brand_dir = Path(raw_dir).resolve() if str(raw_dir).strip() else None

    yaml_data: dict = {}
    if brand_dir and (brand_dir / "brand.yaml").is_file():
        with (brand_dir / "brand.yaml").open("r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh)
            if isinstance(loaded, dict):
                yaml_data = loaded

    def _pick_str(env_name: str, yaml_key: str, default: str) -> str:
        env_val = os.environ.get(env_name)
        if env_val is not None and env_val.strip():
            return env_val.strip()
        yaml_val = yaml_data.get(yaml_key)
        if isinstance(yaml_val, str) and yaml_val.strip():
            return yaml_val.strip()
        return default

    company_key = _pick_str("IMS_COMPANY_KEY", "company_key", "default")
    company_name = _pick_str("IMS_COMPANY_NAME", "company_name", "")
    app_title = _pick_str("IMS_BRAND_TITLE", "app_title", "سامانه مدیریت انبار")
    page_title_suffix = _pick_str(
        "IMS_BRAND_PAGE_SUFFIX",
        "page_title_suffix",
        f"{app_title} (IMS)" if app_title == "سامانه مدیریت انبار" else app_title,
    )
    sidebar_subtitle = _pick_str(
        "IMS_BRAND_SUBTITLE",
        "sidebar_subtitle",
        "قطعات الکترونیک و مکانیک",
    )
    login_title = _pick_str(
        "IMS_BRAND_LOGIN_TITLE",
        "login_title",
        "ورود به سامانه مدیریت انبار" if app_title == "سامانه مدیریت انبار" else f"ورود به {app_title}",
    )
    login_subtitle = _pick_str(
        "IMS_BRAND_LOGIN_SUBTITLE",
        "login_subtitle",
        "سامانه داخلی کنترل موجودی و قطعات",
    )
    logo_alt = _pick_str(
        "IMS_BRAND_LOGO_ALT",
        "logo_alt",
        f"لوگوی {company_name}" if company_name else "لوگوی سازمان",
    )

    primary_raw = _pick_str("IMS_BRAND_PRIMARY_COLOR", "primary_color", DEFAULT_PRIMARY)
    secondary_raw = _pick_str("IMS_BRAND_SECONDARY_COLOR", "secondary_color", DEFAULT_SECONDARY)

    palette_overrides = yaml_data.get("palette") if isinstance(yaml_data.get("palette"), dict) else {}
    primary_palette = _derive_primary_palette(primary_raw, palette_overrides)
    secondary_palette = _derive_secondary_palette(secondary_raw, palette_overrides)

    explicit_logo = os.environ.get("IMS_BRAND_LOGO_FILE") or yaml_data.get("logo_file")
    logo_path = _resolve_logo_file(brand_dir, str(explicit_logo).strip() if explicit_logo else None)
    logo_mime = (
        _LOGO_MIME_BY_EXT.get(logo_path.suffix.lower(), "image/jpeg")
        if logo_path
        else "image/jpeg"
    )

    return {
        "company_key": company_key,
        "company_name": company_name,
        "app_title": app_title,
        "page_title_suffix": page_title_suffix,
        "sidebar_subtitle": sidebar_subtitle,
        "login_title": login_title,
        "login_subtitle": login_subtitle,
        "logo_alt": logo_alt,
        "has_custom_logo": logo_path is not None,
        "logo_path": str(logo_path) if logo_path else None,
        "logo_mimetype": logo_mime,
        "colors": {
            **primary_palette,
            **secondary_palette,
        },
    }


def render_brand_css(brand: dict) -> str:
    """Render validated CSS custom property overrides for the active brand."""
    colors = (brand or {}).get("colors") or {}
    p = _parse_hex(colors.get("primary", ""), DEFAULT_PRIMARY)
    p_hover = _parse_hex(colors.get("primary_hover", ""), "#0F9449")
    p_dark = _parse_hex(colors.get("primary_dark", ""), "#0B7439")
    p_soft = _parse_hex(colors.get("primary_soft", ""), "#ECFDF3")
    p_border = _parse_hex(colors.get("primary_border", ""), "#B7EED0")
    r, g, b = _hex_to_rgb(p)

    s = _parse_hex(colors.get("secondary", ""), DEFAULT_SECONDARY)
    s_hover = _parse_hex(colors.get("secondary_hover", ""), "#EAB22E")
    s_ink = _parse_hex(colors.get("secondary_ink", ""), "#7A5200")
    s_soft = _parse_hex(colors.get("secondary_soft", ""), "#FFF9E6")
    s_border = _parse_hex(colors.get("secondary_border", ""), "#FFE299")

    return (
        ":root {\n"
        f"  --brand-green: {p};\n"
        f"  --brand-green-hover: {p_hover};\n"
        f"  --brand-green-dark: {p_dark};\n"
        f"  --brand-green-soft: {p_soft};\n"
        f"  --brand-green-border: {p_border};\n"
        f"  --brand-focus-ring: rgba({r}, {g}, {b}, 0.2);\n"
        f"  --brand-accent: {s};\n"
        f"  --brand-accent-hover: {s_hover};\n"
        f"  --brand-accent-ink: {s_ink};\n"
        f"  --brand-accent-soft: {s_soft};\n"
        f"  --brand-accent-border: {s_border};\n"
        f"  --accent: var(--brand-green);\n"
        f"  --accent-hover: var(--brand-green-hover);\n"
        f"  --accent-soft: var(--brand-green-soft);\n"
        f"  --info: {p_dark};\n"
        f"  --info-soft: {p_soft};\n"
        "}\n"
    )
