#!/usr/bin/env python3
"""guard-bash: Claude Code PreToolUse hook that blocks the Bash commands
the owner reserves for himself (standing-rules.md: Git and releases, Machine).

Reads the PreToolUse JSON on stdin. For a Bash call it tokenizes the command
(quotes, ; && || | &, newlines, subshells, $( ), backticks, heredocs,
bash -c, eval, env/xargs/timeout-style wrappers) and checks every simple
command. A block prints a "deny" decision and exits 0. An allow prints
nothing, so the normal permission rules still apply. Anything it can't parse
is blocked (fail closed).
git push (owner ruling 2026-12-20): only `git push [-u|--set-upstream] origin <branch>...`
is allowed. Tags, force, delete, mirror/all/prune, other remotes, any other flag, -c/--config-env,
GIT_* environment, refspecs with + or :, and args fed by xargs are blocked. At hook time the
target repos are checked too: each name must be a local branch and not a tag (in the target repo
and every sibling repo), and push.followTags, remote.origin.push/mirror and a non-pixel-hallow
origin push URL block the push.
Known bypasses: a variable or substitution as the command word ($G push), other
interpreters (python -c, node -e), scripts run as files (bash x.sh), and git aliases.

The deny list in settings.json is only a backstop; this file is the rule.
Tests: python3 .claude/hooks/guard-bash.test.py
Python 3.10+, stdlib only. Keep it byte-identical in all four repos.
"""
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys

PUSH_PLAN = "add it to a push-plan script in ~/lattice-backups/ instead"
BRANCH_PUSH = "push a branch as `git push origin <branch>` (optionally -u); tags and deploys go in a release plan for Jason"
RELEASE = "deploys go through a release (the release skill)"
MAX_DEPTH = 8
PH = "__guard_subst__"  # stands in for a $( ) or backtick substitution
ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
PUNCT = set("();<>|&")
HEREDOC = re.compile(r"<<(?!<)")
RESERVED = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}


class Block(Exception):
    pass


class Unparseable(Exception):
    pass


def block(rule, instead):
    raise Block(f"{rule}. {instead[0].upper()}{instead[1:]}.")


_PUSHES = []  # (cd targets seen before it, -C dirs, branch names) for each allowed-so-far git push
_CDS = []  # literal cd/pushd targets in command order; None = not a literal path


def check(command):
    """Return the deny reason for a command string, or None to allow.
    Static only; main() also runs push_dynamic() on the pushes this collects."""
    _PUSHES.clear()
    _CDS.clear()
    try:
        _check_string(command, 0)
        if _PUSHES and re.search(r"\bGIT_[A-Za-z0-9_]*=", command):
            block("git push with GIT_* environment variables set can change what is pushed", BRANCH_PUSH)
    except Block as b:
        return f"guard-bash: {b}"
    except (Unparseable, RecursionError) as e:
        why = str(e) or "nested too deep"
        hint = ""
        if HEREDOC.search(command):
            hint = (" In a heredoc, as in bash: the body ends at the first line equal to the delimiter"
                    " and the lines after it are shell, so pick a delimiter no body line equals;"
                    " $( ) and backticks in the body run unless the delimiter is quoted (<<'EOF').")
        return (f"guard-bash: could not parse the command ({why}), so it is blocked."
                f" Fix the quoting or split it into simpler commands.{hint}")
    return None


# ---------------------------------------------------------------- tokenizing

def _check_string(s, depth):
    if depth > MAX_DEPTH:
        raise Unparseable("nested too deep")
    flat, subs, _ = _scan(s)
    for sub in subs:
        _check_string(sub, depth + 1)
    lex = shlex.shlex(flat, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        tokens = list(lex)
    except ValueError as e:
        raise Unparseable(str(e).lower())
    for argv in _commands(tokens):
        _simple(argv, depth)


def _scan(s, i=0, stop=None):
    """Walk raw shell text once. Returns (flat, subs, end): flat has every
    $( )/backtick replaced by a placeholder, heredoc bodies removed, comments
    dropped and unquoted newlines turned into ';'. subs holds the raw text of
    each substitution (including those in unquoted heredoc bodies)."""
    out, subs, pending = [], [], []
    quote, depth, n = None, 0, len(s)
    arith = None  # paren depth where a (( )) arithmetic command opened: << there is a shift
    shifted = False  # a << was read as a shift in the open (( region
    while i < n:
        c = s[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = None
            i += 1
            continue
        if c == "\\":
            if s.startswith("\\\n", i):
                i += 2
            else:
                out.append(s[i:i + 2])
                i += 2
            continue
        if stop == "`" and c == "`":
            return "".join(out), subs, i
        if quote is None:
            if stop == ")" and c == ")" and depth == 0:
                return "".join(out), subs, i
            if s.startswith("$'", i):  # ANSI-C quoting decodes escapes we can't follow
                raise Unparseable("ANSI-C $'...' quoting")
            if s.startswith('$"', i):  # locale quoting: same as a double quote
                i += 1
                continue
            if c in "'\"":
                quote = c
            elif c == "(":
                if arith is None and s.startswith("((", i):
                    arith = depth
                depth += 1
            elif c == ")":
                depth -= 1
                # (( is arithmetic only if it closes with )), as in bash; else it was two subshells
                if arith is not None and (depth <= arith or (depth == arith + 1 and not s.startswith(")", i + 1))):
                    if depth > arith and shifted:
                        raise Unparseable("<< inside a (( that is not arithmetic")
                    arith, shifted = None, False
            elif c == "#" and (i == 0 or s[i - 1] in " \t\n;&|()<>`"):
                j = s.find("\n", i)
                i = n if j < 0 else j
                continue
            elif c == "\n":
                out.append(" ; ")
                i = _heredoc_bodies(s, i + 1, pending, subs)
                continue
            elif s.startswith("<<", i) and arith is not None:
                shifted = True
                out.append("<<")
                i += 2
                continue
            elif s.startswith("<<", i) and not s.startswith("<<<", i):
                out.append(" ")
                i = _heredoc_op(s, i + 2, pending)
                continue
        elif c == '"':
            quote = None
            out.append(c)
            i += 1
            continue
        if s.startswith("$(", i):
            _, _, j = _scan(s, i + 2, ")")
            subs.append(s[i + 2:j])
            out.append(PH)
            i = j + 1
            continue
        if c == "`":
            _, _, j = _scan(s, i + 1, "`")
            subs.append(s[i + 1:j])
            out.append(PH)
            i = j + 1
            continue
        out.append(c)
        i += 1
    if quote:
        raise Unparseable("unbalanced quote")
    if shifted:
        raise Unparseable("unclosed ((")
    if stop:
        raise Unparseable(f"unclosed {'$(' if stop == ')' else 'backtick'}")
    return "".join(out), subs, i


def _heredoc_op(s, i, pending):
    """Parse the delimiter after '<<'; queue it; return the index after it."""
    strip = s.startswith("-", i)
    if strip:
        i += 1
    while i < len(s) and s[i] in " \t":
        i += 1
    word, quoted, q = [], False, None
    while i < len(s):
        c = s[i]
        if q:
            if c == q:
                q = None
            else:
                word.append(c)
        elif c in "'\"":
            q, quoted = c, True
        elif c == "\\":
            quoted = True
            word.append(s[i + 1:i + 2])
            i += 1
        elif c in " \t\n" or c in PUNCT:
            break
        else:
            word.append(c)
        i += 1
    if q or not word:
        raise Unparseable("bad heredoc delimiter")
    pending.append(("".join(word), quoted, strip))
    return i


def _heredoc_bodies(s, i, pending, subs):
    """Skip the bodies of queued heredocs; collect substitutions from unquoted ones."""
    n = len(s)
    for delim, quoted, strip in pending:
        lines = []
        while i < n:
            j = s.find("\n", i)
            line = s[i:n if j < 0 else j]
            i = n if j < 0 else j + 1
            if (line.lstrip("\t") if strip else line) == delim:
                break
            lines.append(line)
        if not quoted:
            body, k = "\n".join(lines), 0
            while k < len(body):
                if body[k] == "\\":
                    k += 2
                elif body.startswith("$(", k):
                    _, _, j = _scan(body, k + 2, ")")
                    subs.append(body[k + 2:j])
                    k = j + 1
                elif body[k] == "`":
                    _, _, j = _scan(body, k + 1, "`")
                    subs.append(body[k + 1:j])
                    k = j + 1
                else:
                    k += 1
    pending.clear()
    return i


def _commands(tokens):
    """Split tokens into simple commands on ; & | ( ) and drop redirections."""
    cmds, cur, k = [], [], 0
    while k < len(tokens):
        t = tokens[k]
        if t and all(ch in PUNCT for ch in t):
            if ("<" in t or ">" in t) and not t.endswith("("):
                if cur and cur[-1].isdigit():
                    cur.pop()  # the fd in 2>file
                k += 2  # operator and its target
                continue
            if cur:
                cmds.append(cur)
            cur = []
        else:
            cur.append(t)
        k += 1
    if cur:
        cmds.append(cur)
    return cmds


# ---------------------------------------------------------------- dispatch

WRAPPERS = {  # name: (flags that take a value, positionals before the command)
    "env": ({"-u", "--unset", "-C", "--chdir"}, 0),
    "command": (set(), 0),
    "exec": ({"-a"}, 0),
    "nohup": (set(), 0),
    "time": ({"-f", "--format", "-o", "--output"}, 0),
    "nice": ({"-n", "--adjustment"}, 0),
    "timeout": ({"-s", "--signal", "-k", "--kill-after"}, 1),
    "xargs": ({"-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s", "--arg-file", "--delimiter",
               "--max-lines", "--max-args", "--max-procs", "--max-chars", "--process-slot-var"}, 0),
}


def _name(word):
    """Command word -> basename without an @version suffix."""
    base = word.rsplit("/", 1)[-1]
    at = base.find("@", 1)
    return base[:at] if at > 0 else base


def _simple(argv, depth):
    argv = list(argv)
    via_xargs = False
    while argv:
        w = argv[0]
        if w in RESERVED or ASSIGN.match(w):
            argv.pop(0)
        elif _name(w) in WRAPPERS:
            via_xargs |= _name(w) == "xargs"
            argv = _unwrap(_name(w), argv[1:], depth)
        else:
            break
    if via_xargs and argv and _name(argv[0]) == "git" and "push" in argv:
        block("git push under xargs takes extra arguments from stdin, which can't be checked", BRANCH_PUSH)
    if argv:
        handler = HANDLERS.get(_name(argv[0]))
        if handler:
            handler(argv[1:], depth)


def _unwrap(name, args, depth):
    vflags, npos = WRAPPERS[name]
    k = 0
    while k < len(args):
        t = args[k]
        if t == "--":
            k += 1
            break
        if name == "env" and ASSIGN.match(t):
            k += 1
        elif t.startswith("-") and t != "-":
            k += 2 if t in vflags else 1
        else:
            break
    return args[k + npos:]


def _positionals(args, vflags):
    out, k = [], 0
    while k < len(args):
        t = args[k]
        if t == "--":
            return out + args[k + 1:]
        if t in vflags:
            k += 2
            continue
        if not t.startswith("-"):
            out.append(t)
        k += 1
    return out


def _long(t, names, min_len=3):
    """True if --t (or a prefix of it, as git and GNU allow) is one of names."""
    if not t.startswith("--"):
        return False
    name = t[2:].split("=", 1)[0]
    return len(name) >= min_len and any(full.startswith(name) for full in names)


# git ---------------------------------------------------------------------

GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                  "--super-prefix", "--attr-source"}

# sub: (blocking short flags, short flags that take a value,
#       blocking long flags, long flags that take a value)
GIT_FORCE = {
    "branch": ("fDMC", "u", ("force",),
               ("sort", "format", "contains", "no-contains", "merged", "no-merged",
                "points-at", "set-upstream-to")),
    "switch": ("fC", "c", ("force", "discard-changes", "force-create"), ("orphan", "conflict")),
    "worktree": ("fDB", "b", ("force",), ("reason",)),
    "tag": ("fDd", "mFu", ("force", "delete"),
            ("message", "file", "local-user", "sort", "format", "contains", "no-contains",
             "merged", "no-merged", "points-at", "cleanup")),
}


def _git(args, depth):
    k = 0
    cdirs, cfg = [], False
    while k < len(args):
        t = args[k]
        if t in GIT_VALUE_OPTS:
            if t == "-C" and k + 1 < len(args):
                cdirs.append(args[k + 1])
            cfg |= t in ("-c", "--config-env", "--namespace")
            k += 2
        elif t.startswith("-"):
            cfg |= t.startswith(("--config-env=", "--namespace=")) or (t.startswith("-c") and not t.startswith("--"))
            k += 1
        else:
            break
    if k >= len(args):
        return
    sub, rest = args[k], args[k + 1:]
    if sub == "push":
        _git_push(rest, cdirs, cfg)
    if sub == "clean":
        block("git clean deletes untracked files", "remove specific files by name, or ask Jason")
    if sub == "reset" and any(_long(t, ("hard",), 1) for t in rest):
        block("git reset --hard discards work", "commit, or add a new commit that reverts, instead")
    if sub == "rebase":
        for t in rest:
            if t == "--":
                break
            if _long(t, ("interactive",)) or _cluster_has(t, "i", "sSXxC"):
                block("interactive rebase rewrites history and needs a terminal",
                      "use a plain rebase onto main, or new commits")
    if sub in GIT_FORCE:
        _git_force(sub, rest)


RELEASE_TAG = re.compile(r"^[A-Za-z0-9._-]+@\d")  # lattice@0.3.0, api-relay@0.2.2, site@0.1.0
LITERAL_REF = re.compile(r"^[A-Za-z0-9._/@-]+$")
PUSH_TAG = "git push of a tag is reserved for Jason"
PUSH_FORCE = "git push --force (or a +refspec) rewrites published history"
PUSH_DELETE = "git push --delete (or :ref) deletes a remote branch or tag"
PUSH_MIRROR = "git push --mirror/--all/--prune pushes or deletes many refs at once"


def _git_push(rest, cdirs, cfg):
    """Allow only `git push [-u|--set-upstream] origin <branch>...` (owner ruling 2026-12-20)."""
    if cfg:
        block("git push with -c, --config-env or --namespace can change what is pushed", BRANCH_PUSH)
    pos, opts = [], True
    for t in rest:
        if opts and t == "--":
            opts = False
        elif opts and t.startswith("-") and t != "-":
            _push_flag(t)
        else:
            pos.append(t)
    if not pos:
        block("git push needs an explicit remote and branch", BRANCH_PUSH)
    if pos[0] != "origin":
        block(f"git push to a remote other than origin ({pos[0]})", BRANCH_PUSH)
    if len(pos) < 2:
        block("git push needs an explicit branch", BRANCH_PUSH)
    refs = []
    for r in pos[1:]:
        if r.startswith("+"):
            block(PUSH_FORCE, BRANCH_PUSH)
        if r.startswith(":"):
            block(PUSH_DELETE, BRANCH_PUSH)
        if "refs/tags/" in r or r == "tag":
            block(PUSH_TAG, BRANCH_PUSH)
        if ":" in r:
            block("git push src:dst refspecs aren't allowed", BRANCH_PUSH)
        if not LITERAL_REF.match(r) or ".." in r or PH in r:
            block(f"git push needs a literal branch name, not {r!r}", BRANCH_PUSH)
        if RELEASE_TAG.match(r):
            block(f"{PUSH_TAG} ({r} is a release tag name)", BRANCH_PUSH)
        name = r[len("refs/heads/"):] if r.startswith("refs/heads/") else r
        if name.startswith("refs/"):
            block(f"git push of {r} isn't a branch", BRANCH_PUSH)
        refs.append(name)
    _PUSHES.append((list(_CDS), list(cdirs), refs))


def _push_flag(t):
    if t in ("-u", "--set-upstream") or ("=" not in t and _long(t, ("set-upstream",), 5)):
        return
    if t.startswith("--"):
        if _long(t, ("tags", "follow-tags")):
            block(PUSH_TAG, BRANCH_PUSH)
        if _long(t, ("force", "force-with-lease", "force-if-includes")):
            block(PUSH_FORCE, BRANCH_PUSH)
        if _long(t, ("delete",)):
            block(PUSH_DELETE, BRANCH_PUSH)
        if _long(t, ("mirror", "all", "branches", "prune")):
            block(PUSH_MIRROR, BRANCH_PUSH)
        block(f"git push {t.split('=', 1)[0]} isn't allowed (only -u/--set-upstream)", BRANCH_PUSH)
    for ch in t[1:]:
        if ch == "f":
            block(PUSH_FORCE, BRANCH_PUSH)
        if ch == "d":
            block(PUSH_DELETE, BRANCH_PUSH)
        if ch != "u":
            block(f"git push -{ch} isn't allowed (only -u/--set-upstream)", BRANCH_PUSH)


def _git_out(d, *args):
    """git output in repo d with GIT_* stripped from the environment, or None on failure."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        p = subprocess.run(["git", "-C", str(d), *args], capture_output=True, text=True, timeout=10, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def _sibling_repos():
    """Every git checkout next to this repo (the workspace), for the tag lookup."""
    root = pathlib.Path(__file__).resolve().parents[2]
    out = [root]
    try:
        out += [p for p in root.parent.iterdir() if p != root and (p / ".git").exists()]
    except OSError:
        pass
    return out


def push_dynamic(cwd):
    """Repo-level checks for the pushes check() allowed. Returns a deny reason or None."""
    try:
        for cds, cdirs, refs in _PUSHES:
            _push_repo_checks(cwd, cds, cdirs, refs)
    except Block as b:
        return f"guard-bash: {b}"
    return None


def _push_repo_checks(cwd, cds, cdirs, refs):
    base = pathlib.Path(cwd or os.getcwd())
    cands, cur = [base], base
    for t in cds:  # every cd seen earlier in the command, in case it ran in the same shell
        if t is None:
            block("git push after a cd to a computed path can't be checked", BRANCH_PUSH)
        cur = cur / t
        cands.append(cur)
    for c in cdirs:
        if not LITERAL_REF.match(c.replace(" ", "")) or PH in c:
            block("git -C with a computed path can't be checked before a push", BRANCH_PUSH)
        cands = [x / c for x in cands]
    repos = [d for d in cands if _git_out(d, "rev-parse", "--git-dir") is not None]
    if not repos:
        block("git push must run inside a repo (or with -C <repo>)", BRANCH_PUSH)
    for d in repos:
        if (_git_out(d, "config", "--bool", "--get", "push.followTags") or "") == "true":
            block(f"push.followTags is set in {d}, so git push would push tags", BRANCH_PUSH)
        if _git_out(d, "config", "--get-all", "remote.origin.push"):
            block(f"remote.origin.push is set in {d}, so git push ignores the named branch", BRANCH_PUSH)
        if (_git_out(d, "config", "--bool", "--get", "remote.origin.mirror") or "") == "true":
            block(f"remote.origin.mirror is set in {d}", PUSH_MIRROR)
        url = _git_out(d, "remote", "get-url", "--push", "origin") or ""
        if not re.search(r"github\.com[:/]pixel-hallow/", url):
            block(f"origin's push URL in {d} isn't a pixel-hallow GitHub repo", BRANCH_PUSH)
    for name in refs:
        if name in ("HEAD", "@"):
            for d in repos:
                if _git_out(d, "symbolic-ref", "-q", "HEAD") is None:
                    block(f"HEAD is detached in {d}, so git push origin HEAD isn't a branch push", BRANCH_PUSH)
            continue
        for d in repos + _sibling_repos():
            if _git_out(d, "rev-parse", "-q", "--verify", f"refs/tags/{name}") is not None:
                block(f"{PUSH_TAG} ({name} is a tag)", BRANCH_PUSH)
        if not any(_git_out(d, "rev-parse", "-q", "--verify", f"refs/heads/{name}") is not None for d in repos):
            block(f"{name} isn't a local branch", BRANCH_PUSH)


def _cd(args, depth):
    pos = [t for t in args if not t.startswith("-") or t == "-"]
    t = pos[0] if pos else None
    ok = t is not None and t != "-" and not t.startswith("~") and "$" not in t and PH not in t
    _CDS.append(t if ok else None)


def _cluster_has(t, chars, value_chars=""):
    """First char of chars found in a short-flag cluster like -vD, else ''."""
    if not t.startswith("-") or t.startswith("--") or len(t) < 2:
        return ""
    for ch in t[1:]:
        if ch in chars:
            return ch
        if ch in value_chars:
            return ""
    return ""


def _git_force(sub, rest):
    shorts, short_vals, longs, long_vals = GIT_FORCE[sub]
    k = 0
    while k < len(rest):
        t = rest[k]
        k += 1
        if t == "--":
            break
        if t.startswith("--"):
            if _long(t, longs):
                bad = t.split("=", 1)[0]
            elif "=" not in t and _long(t, long_vals):
                k += 1
                continue
            else:
                continue
        elif t.startswith("-") and len(t) > 1:
            bad = _cluster_has(t, shorts, short_vals)
            if not bad:
                for pos, ch in enumerate(t[1:], 1):
                    if ch in short_vals:
                        if pos == len(t) - 1:
                            k += 1  # -m <msg>: the next token is a value, not a flag
                        break
                continue
            bad = "-" + bad
        else:
            continue
        block(f"git {sub} {bad} forces, deletes or overwrites refs",
              "use the safe form (branch -d, switch -c, a new tag name) or ask Jason")


# package managers and wrangler ---------------------------------------------

NPX_VALUE = {"-p", "--package", "-w", "--workspace", "--prefix", "--cwd"}
RUN_WORDS = {"run", "run-script"}
NPM_INSTALL = {"install", "i", "add"}
NPM_VALUE = {"-w", "--workspace", "--prefix", "--loglevel", "--registry", "--userconfig",
             "--globalconfig", "--cache", "--tag", "--otp", "--access", "--scope", "--include",
             "--omit", "--location", "--before", "--script-shell"}
PM_VALUE = {
    "pnpm": {"--filter", "-F", "-C", "--dir", "--workspace-dir", "--reporter", "--loglevel"},
    "yarn": {"--cwd"},
    "bun": {"--cwd", "--filter", "-F", "--config", "-c"},
}
DEPLOYISH = re.compile(r"deploy|rollback", re.I)


def _npx(args, depth):
    """npx / bunx / npm exec / pnpm dlx: check the command they run."""
    k = 0
    while k < len(args):
        t = args[k]
        if t in ("-c", "--call") or t.startswith("--call="):
            call = t.split("=", 1)[1] if "=" in t else (args[k + 1] if k + 1 < len(args) else "")
            _check_string(call, depth + 1)
            k += 1 if "=" in t else 2
        elif t == "--":
            k += 1
            break
        elif t in NPX_VALUE:
            k += 2
        elif t.startswith("-"):
            k += 1
        else:
            break
    _simple(args[k:], depth)


def _run_script(args, vflags):
    pos = _positionals(args, vflags)
    if pos and DEPLOYISH.search(pos[0]):
        block(f"script '{pos[0]}' deploys or rolls back", RELEASE)


def _npm(args, depth):
    k = 0
    while k < len(args):
        t = args[k]
        if t in NPM_VALUE:
            k += 2
            continue
        if not t.startswith("-") and t in RUN_WORDS | NPM_INSTALL | {"exec", "x", "publish"}:
            break
        k += 1
    if k >= len(args):
        return
    sub, rest = args[k], args[k + 1:]
    if sub in RUN_WORDS:
        _run_script(rest, NPM_VALUE)
    elif sub in ("exec", "x"):
        _npx(rest, depth)
    elif sub == "publish":
        block("npm publish is not allowed", "publishing is Jason's call")
    elif sub in NPM_INSTALL:
        for j, t in enumerate(args):
            loc = args[j + 1] if t == "--location" and j + 1 < len(args) else ""
            if t in ("-g", "--global", "--global=true", "--location=global") or loc == "global":
                block("global npm installs change the machine",
                      "add a devDependency (new dependencies need Jason's approval) or use npx")


def _pm(pm):
    """pnpm / yarn / bun: run <script>, dlx/exec, bare <script> and bin fallbacks."""
    vflags = PM_VALUE[pm]

    def handler(args, depth):
        pos = _positionals(args, vflags)
        if not pos:
            return
        sub = pos[0]
        rest = args[args.index(sub) + 1:]
        if sub in RUN_WORDS:
            _run_script(rest, vflags)
        elif sub in ("dlx", "exec", "x"):
            _npx(rest, depth)
        elif sub == "publish":
            block(f"{pm} publish is not allowed", "publishing is Jason's call")
        elif pm == "yarn" and sub == "workspace":
            handler(rest[1:], depth)
        else:
            if DEPLOYISH.search(sub):
                block(f"script '{sub}' deploys or rolls back", RELEASE)
            _simple([sub] + rest, depth)  # `pnpm wrangler deploy` runs the bin

    return handler


WRANGLER_VALUE = {"-c", "--config", "-e", "--env", "--cwd", "--env-file"}


def _wrangler(args, depth):
    pos = _positionals(args, WRANGLER_VALUE)
    a = pos[0] if pos else ""
    b = pos[1] if len(pos) > 1 else ""
    if a in ("deploy", "publish"):
        if "--dry-run" in args:
            return  # bundle checks; the exact flag is required
        block(f"wrangler {a} changes live Cloudflare state",
              RELEASE + "; use `wrangler deploy --dry-run` to check a bundle")
    if a in ("rollback", "secret"):
        what = a
    elif a in ("versions", "pages") and b in ("deploy", "publish", "secret"):
        what = f"{a} {b}"
    else:
        return
    block(f"wrangler {what} changes live Cloudflare state", RELEASE + "; secrets are set by Jason")


# everything else -------------------------------------------------------------

def _rm(args, depth):
    r = f = False
    for t in args:
        if t == "--":
            break
        if t.startswith("--"):
            name = t[2:]
            r |= bool(name) and "recursive".startswith(name)
            f |= bool(name) and "force".startswith(name)
        elif t.startswith("-") and len(t) > 1:
            r |= "r" in t or "R" in t
            f |= "f" in t
    if r and f:
        block("rm with both recursive and force flags",
              "delete specific paths with rm -r (or rm -f for single files), or ask Jason")


def _privileged(name):
    def handler(args, depth):
        block(f"{name} is not allowed on this Bazzite machine (no sudo, dnf, rpm-ostree or system installs)",
              "ask Jason to run it")
    return handler


def _gh(args, depth):
    pos = _positionals(args, {"-R", "--repo", "--hostname"})
    if pos[:1] == ["release"] or pos[:2] == ["workflow", "run"]:
        block(f"gh {' '.join(pos[:2])} acts on GitHub for the whole repo", PUSH_PLAN)


def _shell(args, depth):
    """bash/sh/zsh -c 'string': check the string. A shell reading stdin is blocked,
    unless --version or --help makes it exit before it reads any command
    (`bash --version | head` is a producer on the left of a pipe, not a shell fed by one)."""
    has_c = has_s = exits = False
    k = 0
    while k < len(args):
        t = args[k]
        if t in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            k += 2
            continue
        if t == "--":
            k += 1
            break
        if t.startswith("--command="):
            _check_string(t.split("=", 1)[1], depth + 1)
            return
        if t.startswith(("-", "+")) and len(t) > 1:
            exits |= t in ("--version", "--help")
            has_c |= t == "--command" or (not t.startswith("--") and "c" in t[1:])
            has_s |= not t.startswith("--") and "s" in t[1:]
            k += 1
            continue
        break
    if has_c:
        if k < len(args):
            _check_string(args[k], depth + 1)
    elif exits and not has_s and k >= len(args):
        return
    elif has_s or k >= len(args) or args[k] == "-":
        block("commands fed to a shell on stdin can't be checked",
              "run the commands directly, or use bash -c '...'")


def _eval(args, depth):
    _check_string(" ".join(args), depth + 1)


def _find(args, depth):
    for k, t in enumerate(args):
        if t in ("-exec", "-execdir", "-ok", "-okdir"):
            cmd = []
            for u in args[k + 1:]:
                if u in (";", "+"):
                    break
                cmd.append(u)
            _simple(cmd, depth)


HANDLERS = {
    "git": _git,
    "wrangler": _wrangler,
    "npx": _npx,
    "bunx": _npx,
    "npm": _npm,
    "pnpm": _pm("pnpm"),
    "yarn": _pm("yarn"),
    "bun": _pm("bun"),
    "rm": _rm,
    "gh": _gh,
    "eval": _eval,
    "find": _find,
    "cd": _cd,
    "pushd": _cd,
}
for _sh in ("bash", "sh", "zsh", "dash", "ksh", "fish"):
    HANDLERS[_sh] = _shell
for _priv in ("sudo", "su", "doas", "pkexec", "run0", "dnf", "dnf5", "rpm-ostree"):
    HANDLERS[_priv] = _privileged(_priv)


# ---------------------------------------------------------------- hook entry

def main():
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = (data.get("tool_input") or {}).get("command")
        if not isinstance(command, str):
            reason = "guard-bash: the Bash call has no command string, so it is blocked."
        else:
            reason = check(command) or push_dynamic(data.get("cwd"))
    except Exception as e:  # fail closed: a crash must not let the command through
        reason = f"guard-bash: internal error ({type(e).__name__}: {e}), so the command is blocked. Report it to the orchestrator."
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
