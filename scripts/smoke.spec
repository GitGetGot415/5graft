"""Build the real entry point with an isolated package smoke hook and console output."""
from pathlib import Path

project_root = Path(SPECPATH).resolve().parent
package_analysis, package_exe, package_collect, package_bundle = Analysis, EXE, COLLECT, BUNDLE

def Analysis(*args, **kwargs):
    kwargs["runtime_hooks"] = [str(project_root / "scripts" / "package_smoke_hook.py")]
    return package_analysis(*args, **kwargs)

def EXE(*args, **kwargs):
    kwargs.update(name="5graft-smoke", console=True)
    return package_exe(*args, **kwargs)

def COLLECT(*args, **kwargs):
    kwargs["name"] = "5graft-smoke"
    return package_collect(*args, **kwargs)

def BUNDLE(*args, **kwargs):
    kwargs["name"] = "5graft-smoke.app"
    return package_bundle(*args, **kwargs)

spec = project_root / "scripts" / "5graft.spec"
exec(compile(spec.read_text(encoding="utf-8"), str(spec), "exec"))
