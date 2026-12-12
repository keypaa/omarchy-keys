"""Install the `keys` agent skill, user-wide or into one repo.

User-wide, the skill folder in this checkout is linked into the skills
folder of every agent harness in use, the same list and the same rules as
Omarchy's own `omarchy-agent-skills-link`: a folder or link of the user's own
with the same name wins and is left alone. Since they are links, `git pull`
updates the skill everywhere.

In a repo, the skill is copied (a link into this checkout would break for
anyone else) into `.agents/skills/keys/`, which OpenCode, Pi and Codex read,
and `.claude/skills/keys` is a relative link to it for Claude Code. Both are
meant to be committed.
"""

import os
import re
import shutil

from .model import VERSION, KeysError

NAME = "keys"
SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "skill", NAME)
MARKER = "<!-- Installed by keys %s with `keys skill install --project`. Re-run it to update. -->"
MARKER_RE = re.compile(r"<!-- Installed by keys (\S+) with `keys skill install --project`")

# (harness, its skills folder, the folder whose presence means it's in use).
# ~/.agents/skills is the shared Agent Skills location, always used.
HARNESSES = (
    ("agents", "~/.agents/skills", None),
    ("claude", "~/.claude/skills", "~/.claude"),
    ("codex", "~/.codex/skills", "~/.codex"),
    ("pi", "~/.pi/agent/skills", "~/.pi"),
    ("gemini", "~/.gemini/config/skills", "~/.gemini"),
    ("hermes", "~/.hermes/skills", "~/.hermes"),
)


def _ours(link):
    return os.path.islink(link) and os.path.realpath(link) == os.path.realpath(SOURCE)


def _stale(link):
    """A dead link to a keys checkout that has moved or gone: ours to replace."""
    if not os.path.islink(link) or os.path.exists(link):
        return False
    target = os.readlink(link).rstrip(os.sep)
    return target.endswith(os.path.join("skill", NAME))


def user_targets(only=None):
    """[(harness, link path, in use?)]"""
    out = []
    for harness, folder, marker in HARNESSES:
        if only and harness not in only:
            continue
        in_use = marker is None or os.path.isdir(os.path.expanduser(marker))
        out.append((harness, os.path.join(os.path.expanduser(folder), NAME), in_use))
    return out


def install_user(only=None, say=print):
    done = []
    for harness, link, in_use in user_targets(only):
        if not in_use:
            continue
        if _ours(link):
            say("  %-7s %s (already linked)" % (harness, link))
            done.append(harness)
            continue
        if _stale(link):
            os.unlink(link)
            os.symlink(SOURCE, link)
            say("  %-7s %s (relinked: keys had moved)" % (harness, link))
            done.append(harness)
            continue
        if os.path.lexists(link):
            say("  %-7s %s is the user's own; left alone" % (harness, link))
            continue
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(SOURCE, link)
        say("  %-7s %s" % (harness, link))
        done.append(harness)
    if not done:
        raise KeysError("no harness got the skill")
    return done


def uninstall_user(say=print):
    removed = 0
    for harness, link, _ in user_targets():
        if _ours(link) or _stale(link):
            os.unlink(link)
            say("  %-7s removed %s" % (harness, link))
            removed += 1
    if not removed:
        say("  The skill wasn't installed user-wide.")


def project_paths(root):
    shared = os.path.join(root, ".agents", "skills", NAME)
    claude = os.path.join(root, ".claude", "skills", NAME)
    return shared, claude


def _inside(root, path, last_may_link=False):
    """Refuse a path whose folders inside the repo are symlinks: a cloned repo
    could point .agents at another folder, and install would write there and
    uninstall delete there."""
    parts = os.path.relpath(path, root).split(os.sep)
    current = root
    for i, part in enumerate(parts):
        current = os.path.join(current, part)
        if last_may_link and i == len(parts) - 1:
            break
        if os.path.islink(current):
            raise KeysError("%s is a symlink; keys only installs into real folders of this repo"
                            % os.path.relpath(current))


def installed_version(skill_dir):
    try:
        with open(os.path.join(skill_dir, "SKILL.md"), encoding="utf-8") as f:
            m = MARKER_RE.search(f.read())
    except OSError:
        return None
    return m.group(1) if m else None


def install_project(root, say=print):
    shared, claude = project_paths(root)
    _inside(root, shared)
    _inside(root, claude, last_may_link=True)
    if os.path.exists(shared) and installed_version(shared) is None:
        raise KeysError("%s exists and wasn't installed by keys; move it away first" % os.path.relpath(shared))
    with open(os.path.join(SOURCE, "SKILL.md"), encoding="utf-8") as f:
        text = f.read()
    # The marker goes right after the front matter, so the version is visible
    # and the file stays a valid skill.
    end = text.index("\n---\n", 4) + len("\n---\n")
    text = text[:end] + "\n" + (MARKER % VERSION) + "\n" + text[end:]
    os.makedirs(shared, exist_ok=True)
    before = installed_version(shared)
    with open(os.path.join(shared, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write(text)
    for extra in os.listdir(SOURCE):  # supporting files, if the skill grows any
        if extra != "SKILL.md":
            src = os.path.join(SOURCE, extra)
            dst = os.path.join(shared, extra)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
    say("  %s (%s)" % (os.path.relpath(shared), "updated from %s" % before if before and before != VERSION
                       else "already %s" % VERSION if before else "copied"))

    relative = os.path.relpath(shared, os.path.dirname(claude))
    if os.path.islink(claude) and os.readlink(claude) == relative:
        say("  %s -> %s (already linked)" % (os.path.relpath(claude), relative))
    elif os.path.lexists(claude):
        say("  %s exists and isn't keys' link; left alone" % os.path.relpath(claude))
    else:
        os.makedirs(os.path.dirname(claude), exist_ok=True)
        os.symlink(relative, claude)
        say("  %s -> %s" % (os.path.relpath(claude), relative))


def uninstall_project(root, say=print):
    shared, claude = project_paths(root)
    _inside(root, shared)
    _inside(root, claude, last_may_link=True)
    relative = os.path.relpath(shared, os.path.dirname(claude))
    removed = False
    if os.path.islink(claude) and os.readlink(claude) == relative:
        os.unlink(claude)
        say("  removed %s" % os.path.relpath(claude))
        removed = True
    if installed_version(shared):
        shutil.rmtree(shared)
        say("  removed %s" % os.path.relpath(shared))
        removed = True
    for folder in (os.path.dirname(claude), os.path.dirname(shared)):
        try:
            os.rmdir(folder)  # only if now empty
            os.rmdir(os.path.dirname(folder))
        except OSError:
            pass
    if not removed:
        say("  The skill isn't installed in this repo.")


def status(root):
    """[(where, state)] for every place the skill could be."""
    rows = []
    for harness, link, in_use in user_targets():
        if _ours(link):
            state = "linked"
        elif _stale(link):
            state = "dead link to a moved keys (keys skill install relinks it)"
        elif os.path.lexists(link):
            state = "another skill named keys (left alone)"
        else:
            state = "not installed" if in_use else "harness not in use"
        rows.append(("user  " + harness, state))
    shared, claude = project_paths(root)
    version = installed_version(shared)
    rows.append(("repo  .agents/skills", "copied, %s%s" % (version, "" if version == VERSION else " (update: keys skill install --project)")
                 if version else "not installed"))
    rows.append(("repo  .claude/skills", "linked" if os.path.islink(claude) else "not installed"))
    return rows
