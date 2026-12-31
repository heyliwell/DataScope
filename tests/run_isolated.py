"""Run desktop cases in isolated processes on Windows, each with a fresh Tcl runtime."""
from pathlib import Path
import os
import subprocess
import sys


def run():
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    for key,lib in (("TCL_LIBRARY","tcl8.6"),("TK_LIBRARY","tk8.6")):
        path = Path(sys.base_prefix)/"tcl"/lib
        if path.is_dir():
            env[key]=str(path)
    command=[sys.executable,"-m","pytest","-q","--tb=short"]
    cases=subprocess.check_output(command+["--collect-only","-m","desktop"],env=env,encoding="utf8")
    groups=[["-m","not desktop"]]+[[s] for s in cases.splitlines() if "::" in s]
    if "--coverage" in sys.argv:
        command=[sys.executable,"-m","coverage","run","--parallel-mode","--source=src/datascope",*command[1:]]
    bad=[]
    for group in groups:
        print(" ".join(group),flush=True)
        if subprocess.call(command+group,env=env):
            bad.append(group)
    if bad:
        print("Failed groups",bad)
        return 1
    print("All groups passed")
    return 0


if __name__=="__main__":
    raise SystemExit(run())
