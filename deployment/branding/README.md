# Company Branding Profiles

Each IMS company instance is built from the same shared application codebase (`ims/`) while applying company-specific branding from a dedicated profile folder in this directory.

## Directory Layout

- `afra/` — Production branding profile for Afra (`ims.ultrasonic.ir`):
  - `brand.yaml` — Company name, Persian titles/subtitles, and hex color palette (`#14B45A` / `#FFC846`).
  - `logo.jpg` — Afra trademark logo.
- `company-template/` — Reusable starter template for future companies:
  - `brand.yaml.example` — Documented branding fields.
  - `logo-placeholder.svg` — Sample vector logo placeholder.

## How Branding Is Applied

1. **Build time (`Dockerfile`)**: `BRAND_PROFILE` (for example `afra`) copies `deployment/branding/<BRAND_PROFILE>/` into `/app/branding/active` inside that company's Docker image and sets `IMS_BRAND_DIR=/app/branding/active`.
2. **Runtime (`ims/branding.py`)**: On application startup, IMS loads `/app/branding/active/brand.yaml` and allows optional overrides via `IMS_COMPANY_NAME`, `IMS_BRAND_TITLE`, `IMS_BRAND_SUBTITLE`, `IMS_BRAND_PRIMARY_COLOR`, and `IMS_BRAND_SECONDARY_COLOR` environment variables.
3. **Frontend delivery**:
   - `/brand/theme.css` serves validated `:root` CSS custom property overrides (automatically computing hover, dark, soft tint, border, ink, and focus-ring shades).
   - `/brand/logo` serves the company logo (`svg`, `png`, `jpg`, `webp`, or `ico`) for the login screen, sidebar, mobile header, and browser favicon.
