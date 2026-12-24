#!/usr/bin/env python3
"""Runs one command so that it can read only named folders and write only to one scratch
folder. Linux only, no root, no container, Python standard library only.

    echo '<spec as JSON>' | python3 eval/compare/sandbox.py

Callers use `run()` below, which starts this file as a launcher of its own for each
command. The command is held by the kernel, not by a check of its text:

- Landlock (the Linux security module) denies every file access outside `read` (read and
  execute) and `write`. System programs under /usr are readable; /etc, /proc, /home and
  the rest are not. It also denies signals to processes outside the sandbox.
- A seccomp filter refuses every new socket, and io_uring, which could open one. So there
  is no network, and no way to the services of the host that listen on a local socket,
  which Landlock alone would leave open: through the session bus of the user, a command
  could have another process started outside the sandbox. Pipes and socket pairs work.
- The environment is only what the caller gives. No variable of the harness, so no key,
  reaches the command.
- The launcher stops the command at the deadline and kills everything it started,
  background processes included.

What it does not do: Landlock does not hide that a path exists (`stat` and `cd` work,
listing and reading do not), and there is no limit on the number of processes. It guards
an evaluation against a model that wanders, not a host against an attacker with a kernel
exploit. `run()` refuses to start anything when the kernel lacks what is listed above
(Landlock ABI 6, Linux 6.12).
"""
import ctypes, json, os, platform, resource, select, signal, subprocess, sys, time

MIN_ABI = 6
SYSTEM_READ = ("/usr", "/bin", "/lib", "/lib64")
DEVICES = ("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random")

# linux/landlock.h
CREATE_RULESET, ADD_RULE, RESTRICT_SELF = 444, 445, 446
RULE_PATH = 1
FS_EXECUTE, FS_WRITE_FILE, FS_READ_FILE, FS_READ_DIR, FS_TRUNCATE = 1 << 0, 1 << 1, 1 << 2, 1 << 3, 1 << 14
FS_ALL = (1 << 16) - 1       # every right up to IOCTL_DEV (ABI 5)
FS_FILE = FS_EXECUTE | FS_WRITE_FILE | FS_READ_FILE | FS_TRUNCATE  # the rights a file, not a folder, can have
FS_READ = FS_EXECUTE | FS_READ_FILE | FS_READ_DIR
NET_BIND_TCP, NET_CONNECT_TCP = 1, 2
SCOPE_ABSTRACT_UNIX, SCOPE_SIGNAL = 1, 2
PR_SET_NO_NEW_PRIVS, PR_SET_SECCOMP, PR_SET_CHILD_SUBREAPER = 38, 22, 36

# machine: (AUDIT_ARCH, socket, io_uring_setup)
SECCOMP = {"x86_64": (0xC000003E, 41, 425), "aarch64": (0xC00000B7, 198, 425)}


class Ruleset(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed", ctypes.c_uint64), ("fd", ctypes.c_int32)]


class Filter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]


class Program(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Filter))]


def _libc():
    return ctypes.CDLL(None, use_errno=True)


def _ok(result, what):
    if result < 0:
        raise OSError(ctypes.get_errno(), "%s: %s" % (what, os.strerror(ctypes.get_errno())))
    return result


def unavailable():
    """Why this machine cannot run the sandbox, or None."""
    if not sys.platform.startswith("linux"):
        return "the sandbox needs Linux"
    if platform.machine() not in SECCOMP:
        return "the sandbox has no system call table for %s" % platform.machine()
    abi = _libc().syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    if abi < MIN_ABI:
        return "the sandbox needs Landlock ABI %d (Linux 6.12); this kernel has %s" % (MIN_ABI, abi if abi > 0 else "none")
    return None


def _landlock(libc, read, write):
    attr = Ruleset(FS_ALL, NET_BIND_TCP | NET_CONNECT_TCP, SCOPE_ABSTRACT_UNIX | SCOPE_SIGNAL)
    rules = _ok(libc.syscall(CREATE_RULESET, ctypes.byref(attr), ctypes.c_size_t(ctypes.sizeof(attr)), ctypes.c_uint32(0)),
                "landlock_create_ruleset")

    def allow(path, rights):
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
        try:
            if not os.path.isdir(path):
                rights &= FS_FILE
            rule = PathRule(rights, fd)
            _ok(libc.syscall(ADD_RULE, rules, RULE_PATH, ctypes.byref(rule), ctypes.c_uint32(0)), "landlock_add_rule " + path)
        finally:
            os.close(fd)

    for p in SYSTEM_READ:
        if os.path.exists(p):
            allow(os.path.realpath(p), FS_READ)
    for p in DEVICES:
        allow(p, FS_READ_FILE | FS_WRITE_FILE)
    for p in read:
        allow(p, FS_READ)
    for p in write:
        allow(p, FS_ALL)
    _ok(libc.syscall(RESTRICT_SELF, rules, ctypes.c_uint32(0)), "landlock_restrict_self")
    os.close(rules)


def _no_sockets(libc):
    arch, nr_socket, nr_uring = SECCOMP[platform.machine()]
    load, equal, above, ret = 0x20, 0x15, 0x35, 0x06  # LD|W|ABS, JMP|JEQ|K, JMP|JGE|K, RET|K
    allow, refuse, kill = 0x7FFF0000, 0x00050000 | 1, 0x80000000  # ALLOW, ERRNO EPERM, KILL_PROCESS
    code = [(load, 0, 0, 4), (equal, 1, 0, arch), (ret, 0, 0, kill),
            (load, 0, 0, 0), (above, 0, 1, 0x40000000), (ret, 0, 0, refuse),  # the x32 calls of x86_64
            (equal, 1, 0, nr_uring), (equal, 0, 1, nr_socket), (ret, 0, 0, refuse), (ret, 0, 0, allow)]
    filters = (Filter * len(code))(*[Filter(*c) for c in code])
    program = Program(len(code), filters)
    _ok(libc.prctl(PR_SET_SECCOMP, 2, ctypes.byref(program), 0, 0), "seccomp")


def _child(spec, out):
    """In the forked child: enter the sandbox and become the command."""
    libc = _libc()
    os.setsid()
    null = os.open("/dev/null", os.O_RDONLY)
    os.dup2(null, 0)
    os.dup2(out, 1)
    os.dup2(out, 2)
    os.closerange(3, 256)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 28, 1 << 28))
    os.chdir(spec["cwd"])
    _ok(libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "no_new_privs")
    _landlock(libc, spec["read"], spec["write"])
    _no_sockets(libc)
    os.execve(spec["argv"][0], spec["argv"], spec["env"])


def _descendants(pid):
    found = []
    try:
        for task in os.listdir("/proc/%d/task" % pid):
            with open("/proc/%d/task/%s/children" % (pid, task)) as f:
                for child in f.read().split():
                    found += [int(child)] + _descendants(int(child))
    except OSError:
        pass
    return found


def _kill_all():
    """Kills and reaps every descendant. Orphans come back to this process (subreaper)."""
    while True:
        for pid in _descendants(os.getpid()):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return
        time.sleep(0.005)


def launch(spec):
    """The launcher: starts the command, holds the deadline, returns its result."""
    _ok(_libc().prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0), "subreaper")
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            _child(spec, w)
        except BaseException as e:  # never return into the launcher's code
            os.write(2, ("sandbox: %s\n" % e).encode())
        os._exit(126)
    os.close(w)
    deadline = time.time() + spec["timeout"]
    kept, cut, status, open_pipe = b"", False, None, True

    def drain(wait):
        nonlocal kept, cut, open_pipe
        while open_pipe and select.select([r], [], [], wait)[0]:
            data = os.read(r, 65536)
            open_pipe = bool(data)
            room = spec["limit"] - len(kept)
            kept, cut = kept + data[:room], cut or len(data) > room
            wait = 0

    while status is None and time.time() < deadline:
        drain(0.02)
        if not open_pipe:
            time.sleep(0.005)
        done, st = os.waitpid(pid, os.WNOHANG)
        status = st if done else None
    timed_out = status is None
    _kill_all()  # what the command left running holds the pipe
    drain(0)
    code = None if timed_out else os.waitstatus_to_exitcode(status)
    return {"code": code, "timed_out": timed_out, "cut": cut, "output": kept.decode(errors="replace")}


def run(argv, cwd, env, read=(), write=(), timeout=60, limit=1 << 20):
    """{"code", "timed_out", "cut", "output"}: stdout and stderr together, the first
    `limit` bytes. Raises when the sandbox is not available or did not start."""
    why = unavailable()
    if why:
        raise RuntimeError(why)
    real = lambda ps: [os.path.realpath(p) for p in ps]
    spec = {"argv": list(argv), "cwd": os.path.realpath(cwd), "env": dict(env), "read": real(read), "write": real(write),
            "timeout": timeout, "limit": limit}
    p = subprocess.run([sys.executable, "-I", os.path.abspath(__file__)], input=json.dumps(spec), capture_output=True,
                       text=True, env={"PATH": "/usr/bin:/bin"}, timeout=timeout + 30)
    if p.returncode != 0:
        raise RuntimeError("the sandbox launcher failed: " + p.stderr[-500:])
    out = json.loads(p.stdout)
    if out["code"] == 126 and out["output"].startswith("sandbox: "):
        raise RuntimeError(out["output"].strip())
    return out


if __name__ == "__main__":
    json.dump(launch(json.load(sys.stdin)), sys.stdout)
