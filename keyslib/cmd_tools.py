"""keys skill and keys doctor."""

import json
import sys

from . import skill
from .cmd_projects import repo_root
from .model import VERSION
from .ui import say


def cmd_skill(store, args):
    if args.action == "status":
        rows = skill.status(repo_root())
        width = max(len(w) for w, _ in rows)
        for where, state in rows:
            say("%s  %s" % (where.ljust(width), state))
        return
    root = repo_root()
    if args.action == "install":
        if args.project:
            say("Installing the keys skill into %s:" % root)
            skill.install_project(root, say=say)
            say("Commit .agents/skills/keys and .claude/skills/keys so every agent in this repo gets it.")
        else:
            only = set(args.harness.split(",")) if args.harness else None
            say("Linking the keys skill into your agent harnesses:")
            skill.install_user(only, say=say)
            say("Agents pick it up in their next session.")
    else:
        if args.project:
            skill.uninstall_project(root, say=say)
        else:
            skill.uninstall_user(say=say)

def cmd_doctor(store, args):
    from . import doctor

    def factory():
        if store is not None:
            return store
        from .store import KeyringStore
        return KeyringStore(prompt=False)  # the doctor only looks

    findings = doctor.run_checks(factory)
    if args.json:
        json.dump([f.as_dict() for f in findings], sys.stdout, ensure_ascii=False)
        sys.stdout.write("\n")
        return 1 if any(f.status == doctor.FAIL for f in findings) else 0
    say("keys %s doctor\n" % VERSION)
    return doctor.report(findings, say, color=sys.stdout.isatty())
