"""Settings. The CRM token lives in .env, which is never committed."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PARENT_NAME = "Bellhaven Senior Living"

# From the About page: Harborview joined as a whole group in 2025, Cedar Trail sent only "select
# communities" in 2026. Used only to break ties between duplicate copies, in this order.
PREDECESSORS = ["Harborview Care Group", "Cedar Trail Communities"]

# Website wording -> CRM care type
CARE_TYPES = {
    "Assisted Living": "Assisted Living",
    "Memory Support": "Memory Care",
    "Short-Term Rehabilitation & Nursing": "Skilled Nursing",
}


def load_env():
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    os.environ.setdefault(k, v)
    base, token = os.environ.get("CRM_BASE", ""), os.environ.get("CRM_TOKEN", "")
    if not base or not token:
        raise SystemExit("Copy .env.example to .env and add your CRM token first.")
    return base.rstrip("/"), token
