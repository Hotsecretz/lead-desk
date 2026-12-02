"""Reads config/checklist.yaml strictly.

The checklist decides how many boxes an editor must tick before Assign
unlocks. A typo must never quietly give leads FEWER boxes, so anything the
loader does not understand stops the run with a plain message saying what
to fix, before any document is fetched or any AI call is paid for.
(Written from an independent review on 19 Nov 2026.)"""
import yaml

from .analyse import CATEGORIES as CATS
SEVS = ["High", "Medium", "Low"]

class ChecklistError(ValueError):
    pass

class _NoDupLoader(yaml.SafeLoader):
    pass
def _map(loader, node, deep=False):
    keys = set()
    for k, _ in node.value:
        kv = loader.construct_object(k, deep=deep)
        if str(kv) in keys:
            raise ChecklistError(f"checklist.yaml line {k.start_mark.line+1}: '{kv}' appears twice. Keep one.")
        keys.add(str(kv))
    return loader.construct_mapping(node, deep)
_NoDupLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _map)

def _strs(v, where):
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        raise ChecklistError(f"checklist.yaml {where}: expected a list of boxes, one per line starting with '- '.")
    out = []
    for x in v:
        if isinstance(x, dict):
            raise ChecklistError(f"checklist.yaml {where}: a box contains a colon (:). Put the whole box in double quotes.")
        if not isinstance(x, (str, int, float)) or not str(x).strip():
            raise ChecklistError(f"checklist.yaml {where}: empty or unreadable box.")
        out.append(str(x).strip())
    return out

def _only(d, allowed, where):
    if not isinstance(d, dict):
        raise ChecklistError(f"checklist.yaml {where}: expected settings under it, indented with spaces.")
    bad = [k for k in d if str(k) not in allowed]
    if bad:
        raise ChecklistError(f"checklist.yaml {where}: unknown word '{bad[0]}'. Allowed here: {', '.join(allowed)}.")

def parse_checklist(text, source_ids):
    try:
        data = yaml.load(text, Loader=_NoDupLoader) or {}
    except ChecklistError:
        raise
    except yaml.YAMLError as e:
        m = getattr(e, "problem_mark", None)
        hint = " Use spaces, not tabs." if "\t" in text else " Check the indentation and quotes."
        raise ChecklistError(f"checklist.yaml could not be read near line {m.line+1 if m else '?'}.{hint}") from None
    _only(data, ["ai_suggestions_per_level", "levels"], "top level")
    cap = data.get("ai_suggestions_per_level", 2)
    if isinstance(cap, bool) or not isinstance(cap, int) or not 0 <= cap <= 4:
        raise ChecklistError("checklist.yaml: ai_suggestions_per_level must be a whole number from 0 to 4.")
    levels = {str(k): v for k, v in (data.get("levels") or {}).items()}
    if sorted(levels) != ["3", "4", "5"]:
        raise ChecklistError(f"checklist.yaml: 'levels' must have exactly \"3\", \"4\" and \"5\" (found {sorted(levels) or 'none'}).")
    out = {"ai_suggestions_per_level": cap, "levels": {}}
    lookup = {"source": {s.lower(): s for s in source_ids}, "category": {c.lower(): c for c in CATS},
              "severity": {s.lower(): s for s in SEVS}}
    for lv in ("3", "4", "5"):
        spec = levels[lv]; w = f"level {lv}"
        _only(spec, ["always", "extra"], w)
        always = _strs(spec.get("always"), w + " always") if spec.get("always") is not None else []
        if not always:
            raise ChecklistError(f"checklist.yaml {w}: needs at least one 'always' box.")
        extras = []
        for i, x in enumerate(spec.get("extra") or []):
            wx = f"{w} extra #{i+1}"
            _only(x, ["when", "box"], wx)
            if "box" not in x or "when" not in x:
                raise ChecklistError(f"checklist.yaml {wx}: needs both 'when' and 'box'.")
            box = _strs(x["box"], wx)
            if len(box) != 1:
                raise ChecklistError(f"checklist.yaml {wx}: 'box' must be one box.")
            _only(x["when"], ["source", "category", "severity"], wx + " when")
            when = {}
            for k, vals in x["when"].items():
                canon = []
                for v in _strs(vals, f"{wx} when {k}"):
                    if v.lower() not in lookup[k]:
                        raise ChecklistError(f"checklist.yaml {wx}: '{v}' is not a known {k}. Known: {', '.join(lookup[k].values())}.")
                    canon.append(lookup[k][v.lower()])
                when[k] = canon
            if not any(when.values()):
                raise ChecklistError(f"checklist.yaml {wx}: 'when' is empty, so the box would never appear. Move it to 'always'.")
            extras.append({"when": when, "box": box[0]})
        out["levels"][lv] = {"always": always, "extra": extras}
    return out
