#!/usr/bin/env python3
"""Runs one command so that it can read only named folders and write only to one scratch
folder. Linux only, no root, no container, Python standard library only.

    echo '<spec as JSON>' | python3 eval/compare/sandbox.py

Callers use `run()` below, which starts this file as a launcher of its own for each
command. The command is held by the kernel, not by a check of its text:

- Landlock (the Linux security module) denies every file access outside `read` (read and
  execute) and `write`. The distribution's programs (SYSTEM_READ) are readable; /etc,
  /proc, /home, /usr/local and the rest are not. It also denies signals to processes
  outside the sandbox.
- A seccomp filter refuses what Landlock leaves open to a process of the same user:
  every socket and socket pair, and io_uring, so there is no network and no way to a
  service of the host that listens on a local socket; changing the permissions, owner,
  times or attributes of a file, anywhere, scratch included (`chmod` and `touch` say so);
  reading or listing extended attributes, which then look as if no file system had any;
  the limits and priority of other processes; System V and POSIX queues and shared
  memory, and keyrings. It refuses `uname` too, which would tell the machine's name.
- The environment is only what the caller gives. No variable of the harness, so no key,
  reaches the command.
- The launcher stops the command at the deadline, or when the caller is interrupted, and
  kills everything it started, background processes included.

What it does not do: Landlock does not hide that a path exists, its size and dates or
where a link points (`stat`, `readlink` and `cd` work, listing and reading do not), the
distribution's files can be read, and there is no limit on processes or memory. It guards
an evaluation against a model that wanders, not a host against an attacker with a kernel
exploit. `run()` refuses to start anything when the kernel lacks what is listed above
(Landlock ABI 6, Linux 6.12, and the list of a process's children in /proc).
"""
import ctypes, errno, json, os, platform, select, signal, subprocess, sys, time

MIN_ABI = 6
CHILDREN = "/proc/%d/task/%s/children"
SYSTEM_READ = ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/libexec", "/usr/share", "/bin", "/lib", "/lib64")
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

# asm/unistd.h: what the filter refuses. The numbers from 424 up are the same everywhere.
REFUSED = {
    "x86_64": {
        "socket": 41, "socketpair": 53, "uname": 63,
        "chmod": 90, "fchmod": 91, "fchmodat": 268, "chown": 92, "fchown": 93, "lchown": 94, "fchownat": 260,
        "utime": 132, "utimes": 235, "futimesat": 261, "utimensat": 280,
        "setxattr": 188, "lsetxattr": 189, "fsetxattr": 190, "removexattr": 197, "lremovexattr": 198, "fremovexattr": 199,
        "setpriority": 141, "sched_setparam": 142, "sched_setscheduler": 144, "sched_setaffinity": 203, "sched_setattr": 314, "ioprio_set": 251,
        "shmget": 29, "shmat": 30, "shmctl": 31, "semget": 64, "semop": 65, "semctl": 66, "semtimedop": 220,
        "msgget": 68, "msgsnd": 69, "msgrcv": 70, "msgctl": 71, "mq_open": 240, "mq_unlink": 241,
        "add_key": 248, "request_key": 249, "keyctl": 250},
    "aarch64": {
        "socket": 198, "socketpair": 199, "uname": 160,
        "fchmod": 52, "fchmodat": 53, "fchownat": 54, "fchown": 55, "utimensat": 88,
        "setxattr": 5, "lsetxattr": 6, "fsetxattr": 7, "removexattr": 14, "lremovexattr": 15, "fremovexattr": 16,
        "setpriority": 140, "sched_setparam": 118, "sched_setscheduler": 119, "sched_setaffinity": 122, "sched_setattr": 274, "ioprio_set": 30,
        "shmget": 194, "shmctl": 195, "shmat": 196, "semget": 190, "semctl": 191, "semtimedop": 192, "semop": 193,
        "msgget": 186, "msgctl": 187, "msgrcv": 188, "msgsnd": 189, "mq_open": 180, "mq_unlink": 181,
        "add_key": 217, "request_key": 218, "keyctl": 219}}
REFUSED_EVERYWHERE = {"io_uring_setup": 425, "fchmodat2": 452, "setxattrat": 463, "removexattrat": 466, "file_setattr": 469}
# Refused as "not supported", which programs such as ls and cp take for a file without any.
UNSUPPORTED = {
    "x86_64": {"getxattr": 191, "lgetxattr": 192, "fgetxattr": 193, "listxattr": 194, "llistxattr": 195, "flistxattr": 196},
    "aarch64": {"getxattr": 8, "lgetxattr": 9, "fgetxattr": 10, "listxattr": 11, "llistxattr": 12, "flistxattr": 13}}
UNSUPPORTED_EVERYWHERE = {"getxattrat": 464, "listxattrat": 465}
# machine: (AUDIT_ARCH, ioctl, prlimit64); these two are refused for some arguments only
SECCOMP = {"x86_64": (0xC000003E, 16, 302), "aarch64": (0xC00000B7, 29, 261)}
SET_FILE_FLAGS = (0x40086602, 0x401C5820)  # FS_IOC_SETFLAGS, FS_IOC_FSSETXATTR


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
    if not os.path.exists(CHILDREN % (os.getpid(), os.getpid())):
        return "the sandbox needs /proc/<pid>/task/<tid>/children (CONFIG_PROC_CHILDREN) to stop what a command started"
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


def _filter(libc):
    arch, nr_ioctl, nr_prlimit = SECCOMP[platform.machine()]
    load, equal, above, ret = 0x20, 0x15, 0x35, 0x06  # LD|W|ABS, JMP|JEQ|K, JMP|JGE|K, RET|K
    allow, refuse, kill = 0x7FFF0000, 0x00050000 | 1, 0x80000000  # ALLOW, ERRNO EPERM, KILL_PROCESS
    code = [(load, 0, 0, 4), (equal, 1, 0, arch), (ret, 0, 0, kill),
            (load, 0, 0, 0), (above, 0, 1, 0x40000000), (ret, 0, 0, refuse)]  # the x32 calls of x86_64
    for number in list(REFUSED[platform.machine()].values()) + list(REFUSED_EVERYWHERE.values()):
        code += [(equal, 0, 1, number), (ret, 0, 0, refuse)]
    for number in list(UNSUPPORTED[platform.machine()].values()) + list(UNSUPPORTED_EVERYWHERE.values()):
        code += [(equal, 0, 1, number), (ret, 0, 0, 0x00050000 | errno.EOPNOTSUPP)]
    # The lower half of an argument, on these little-endian machines: 16 is the first, 24 the second.
    code += [(equal, 0, 5, nr_ioctl), (load, 0, 0, 24), (equal, 1, 0, SET_FILE_FLAGS[0]), (equal, 0, 1, SET_FILE_FLAGS[1]),
             (ret, 0, 0, refuse), (ret, 0, 0, allow),
             (equal, 0, 3, nr_prlimit), (load, 0, 0, 16), (equal, 1, 0, 0), (ret, 0, 0, refuse),  # another process than oneself
             (ret, 0, 0, allow)]
    filters = (Filter * len(code))(*[Filter(*c) for c in code])
    program = Program(len(code), filters)
    _ok(libc.prctl(PR_SET_SECCOMP, 2, ctypes.byref(program), 0, 0), "seccomp")


def _child(spec, out):
    """In the forked child: enter the sandbox and become the command."""
    import resource  # not on every platform that imports this file to ask unavailable()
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
    _filter(libc)
    os.execve(spec["argv"][0], spec["argv"], spec["env"])


def _descendants(pid):
    found = []
    try:
        for task in os.listdir("/proc/%d/task" % pid):
            with open(CHILDREN % (pid, task)) as f:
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
    """The launcher: starts the command, holds the deadline, returns its result. SIGINT and
    SIGTERM end it early; whatever ends it, nothing it started is left."""
    stopped = []

    def stop(number, _):
        if not stopped:  # one is enough, and a second must not interrupt the killing
            stopped.append(number)
            raise KeyboardInterrupt
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, stop)
    try:
        return _launch(spec)
    finally:
        stopped.append(None)
        _kill_all()


def _launch(spec):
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
    kept, cut, status, open_pipe, killed = b"", False, None, True, False

    def drain(wait):
        nonlocal kept, cut, open_pipe
        while open_pipe and (killed or time.time() < deadline) and select.select([r], [], [], wait)[0]:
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
    killed = True  # nobody writes any more, so what is left in the pipe ends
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
    p = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, env={"PATH": "/usr/bin:/bin"})
    with p:
        try:
            answer, errors = p.communicate(json.dumps(spec), timeout=timeout + 30)
        except BaseException:
            p.terminate()  # and not kill: the launcher still has to stop what it started
            raise          # leaving `with` waits for it
    if p.returncode != 0:
        raise RuntimeError("the sandbox launcher failed: " + errors[-500:])
    out = json.loads(answer)
    if out["code"] == 126 and out["output"].startswith("sandbox: "):
        raise RuntimeError(out["output"].strip())
    return out


if __name__ == "__main__":
    json.dump(launch(json.load(sys.stdin)), sys.stdout)
