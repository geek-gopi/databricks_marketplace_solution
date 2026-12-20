# Databricks notebook source
# MAGIC %md
# MAGIC Puts the Git repo that contains `cost_guard` on the notebook path.
# MAGIC Other notebooks run this with `%run ./_bootstrap`.

# COMMAND ----------
import sys
from pathlib import Path


def _find_repo_root() -> Path:
    starts: list[Path] = []
    file_path = globals().get("__file__")
    if file_path:
        starts.append(Path(file_path).resolve().parent)
    starts.append(Path.cwd())
    try:
        raw = dbutils.notebook.entry_point.getDbutils().notebook().getContext().notebookPath().get()
        workspace_path = Path("/Workspace") / str(raw).lstrip("/")
        starts.extend((workspace_path, workspace_path.parent, Path(str(raw))))
    except Exception:
        pass

    seen: set[str] = set()
    for start in starts:
        for candidate in (start, *start.parents):
            key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            if (candidate / "cost_guard" / "__init__.py").is_file():
                return candidate
    raise FileNotFoundError(
        "Could not find the cost_guard package. Open this notebook from the Git folder that contains cost_guard/."
    )


cost_guard_root = _find_repo_root()
root_text = str(cost_guard_root)
if root_text not in sys.path:
    sys.path.insert(0, root_text)
print(f"cost_guard repo: {cost_guard_root}")
