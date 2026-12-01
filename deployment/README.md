# IMS Multi-Instance Deployment Assets

This directory contains all infrastructure, configuration templates, branding profiles, management scripts, and operational documentation required to deploy one or more isolated **Inventory Management System (IMS)** instances behind a single shared Nginx reverse proxy on Ubuntu 22.04 LTS.

## Directory Structure

```text
deployment/
├── README.md
├── branding/
│   ├── README.md
│   ├── afra/                           # Afra logo & trademark palette (#14B45A / #FFC846)
│   └── company-template/               # Starter branding template for future companies
├── instances/
│   ├── README.md
│   └── afra.env.example                # Afra non-secret config template (ims.ultrasonic.ir)
├── nginx/
│   ├── README.md
│   ├── docker-compose.yml              # Independent ims-proxy Compose project (Nginx + Certbot)
│   ├── nginx.conf                      # Main config (1 worker, 127.0.0.11 DNS, 55m upload limit)
│   ├── snippets/
│   │   ├── proxy-params.conf
│   │   └── ssl-params.conf
│   └── sites/
│       ├── ims-afra.conf               # Active routing for ims.ultrasonic.ir -> ims-afra-app:8000
│       └── ims-company.conf.template   # Template for future company domains
├── scripts/
│   ├── _common.sh                      # Shared instance validation & Compose wrapper
│   ├── init-env.sh                     # Generates <instance>.env (0600) with strong secrets
│   ├── build.sh                        # Builds company-specific image sequentially
│   ├── start.sh                        # Starts one company instance (db + app)
│   ├── stop.sh                         # Stops one company instance (preserves volumes)
│   ├── restart.sh                      # Restarts one company instance
│   ├── update.sh                       # Rebuilds & rolls out app container for one instance
│   ├── logs.sh                         # Streams logs for one instance
│   ├── backup.sh                       # Checksummed PostgreSQL + CAD files backup
│   ├── restore.sh                      # Verified interactive restore for one instance
│   └── issue-ssl.sh                    # Let's Encrypt issuance, self-signed bootstrap, & renewal
└── docs/
    ├── DEPLOYMENT_ARCHITECTURE.md      # Complete architectural reference & Mermaid diagrams
    └── VPS_DEPLOYMENT_GUIDE.md         # Step-by-step fresh Ubuntu 22.04 operational guide
```

## Documentation Entry Points

1. **Architecture Reference**: [`docs/DEPLOYMENT_ARCHITECTURE.md`](docs/DEPLOYMENT_ARCHITECTURE.md)
2. **Step-by-Step Ubuntu 22.04 Runbook**: [`docs/VPS_DEPLOYMENT_GUIDE.md`](docs/VPS_DEPLOYMENT_GUIDE.md)
