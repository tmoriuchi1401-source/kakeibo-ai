"""Business command view, excluding only the exact tested logging bootstrap."""
from pathlib import Path
CORE=(Path(__file__).resolve().parents[1]/'.github/scripts/mask_sensitive_env.py').read_text(encoding='utf8')
MASK_COMMAND="python3 - <<'KAKEIBO_MASK_PY'\n"+CORE+"KAKEIBO_MASK_PY\n"

def business_run(step):
    value=step.get('run','')
    if value.startswith(MASK_COMMAND):value=value[len(MASK_COMMAND):]
    return value.rstrip('\n')
