/* The only privileged part of Lintel. Runs in the dedicated WSL distribution.
 * It mounts drive letters in a private namespace, enters the trusted OS tree,
 * and drops all privilege before loading Python or interpreting a directive. */
#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/file.h>
#include <sys/statfs.h>
#include <linux/magic.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define VOLUMES "/os/.ephemeral/volumes"
#define USB "/run/lintel/source"
#define VIEWS "/run/lintel/views"
#define STATE "/lintel-data"
#define PYTHON "/the one/software/python/bin/python"
#define ENTRY "/the one/build/lintel/main.py"
#define SAFE (MS_NOSUID | MS_NODEV | MS_NOEXEC)

static void fail(const char *what) {
    fprintf(stderr, "lintel: %s: %s\n", what, strerror(errno));
    exit(125);
}

static void bind_readonly(const char *source, const char *target, int devices) {
    if (mount(source, target, NULL, MS_BIND, NULL) ||
        mount(NULL, target, NULL, MS_BIND | MS_REMOUNT | MS_RDONLY |
              MS_NOSUID | MS_NOEXEC | (devices ? 0 : MS_NODEV), NULL))
        fail(target);
}

static int descriptor(const char *s) {
    if (strlen(s) != 40 || s[0] < 'A' || s[0] > 'Z' || !strchr("WTD", s[1])
        || !strchr("RF", s[2]) || (!strchr("RW", s[3]) && !(s[1] == 'T' && s[3] == 'O'))) return 0;
    for (int i = 0; i < 36; ++i) {
        int hyphen = i == 8 || i == 13 || i == 18 || i == 23;
        if (hyphen ? s[i+4] != '-' : !isxdigit((unsigned char)s[i+4])) return 0;
    }
    return 1;
}

static int volume(const char *s, const char *target) {
    char source[] = {s[0], ':', 0};
    pid_t child = fork();
    if (child < 0) fail("mount helper");
    if (!child) {
        if (dup2(STDERR_FILENO, STDOUT_FILENO) < 0) _exit(125);
        const char *options = s[3] != 'W'
            ? "uid=1000,gid=1000,nosuid,nodev,noexec,ro"
            : "uid=1000,gid=1000,nosuid,nodev,noexec";
        execl("/sbin/mount.drvfs", "mount.drvfs", source, target, "-o", options, (char*)NULL);
        _exit(125);
    }
    int status;
    while (waitpid(child, &status, 0) < 0) if (errno != EINTR) fail("wait for volume");
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static void directory(const char *name, mode_t mode) {
    struct stat st;
    if (mkdir(name, mode) && errno != EEXIST) fail(name);
    if (lstat(name, &st) || !S_ISDIR(st.st_mode) || st.st_uid != 0) {
        errno = EPERM;
        fail(name);
    }
}

/* A read-only installation of The One OS is still useful as a complete live lower
 * tree. Share one kernel overlay per volume until the WSL instance stops, so
 * concurrent commands never compete for an upper/work directory. Its storage
 * belongs to this Windows profile, outside the user-visible filesystem. */
static void prepare_view(const char *s) {
    char lower[128], view[128], state[128], upper[192], work[192], options[1024];
    snprintf(lower, sizeof(lower), USB "/%s", s+4);
    snprintf(view, sizeof(view), VIEWS "/%s", s+4);
    snprintf(state, sizeof(state), STATE "/%s", s+4);
    snprintf(upper, sizeof(upper), "%s/upper", state);
    snprintf(work, sizeof(work), "%s/work", state);

    directory("/run/lintel", 0700);
    directory(USB, 0700);
    directory(VIEWS, 0700);
    directory(STATE, 0700);
    directory(state, 0700);
    int lock = open(state, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (lock < 0 || flock(lock, LOCK_EX)) fail("lock USB layer");
    struct statfs fs;
    if (statfs(view, &fs) || fs.f_type != OVERLAYFS_SUPER_MAGIC) {
        directory(view, 0700);
        directory(lower, 0700);
        struct stat a, b;
        if (stat(USB, &a) || stat(lower, &b)) fail("USB mount");
        if (a.st_dev == b.st_dev && !volume(s, lower)) fail("read-only USB");
        directory(work, 0700);
        if (mkdir(upper, 0755) == 0) {
            // Give the normal user their own top-level tiers. Do not change
            // permissions on the underlying removable filesystem.
            for (const char **p = (const char *[]){ "master", "master/development", "software", NULL }; *p; p++) {
                char path[256];
                snprintf(path, sizeof(path), "%s/%s", upper, *p);
                if (mkdir(path, 0755) || chown(path, 1000, 1000)) fail("USB data tier");
            }
            if (chown(upper, 1000, 1000)) fail("USB layer");
        } else if (errno != EEXIST) fail("USB layer");
        snprintf(options, sizeof(options),
                 "lowerdir=%s,upperdir=%s,workdir=%s,index=off,redirect_dir=off", lower, upper, work);
        if (mount("overlay", view, "overlay", SAFE, options)) fail("writable USB view");
    }
    close(lock);
}

/* Never execute a binary from removable media. Absolute /master and /software
 * in user programs should see the same data as drive 1 in Brick. */
static void user_data(const char *root, const char *name) {
    char source[256], target[128];
    snprintf(source, sizeof(source), "%s/%s", root, name);
    int fd = open(source, O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) fail("invalid volume for The One OS");
    snprintf(source, sizeof(source), "/proc/self/fd/%d", fd);
    snprintf(target, sizeof(target), "/os/%s", name);
    if (mount(source, target, NULL, MS_BIND, NULL)) fail("user tier");
    close(fd);
}

/* WSL's mount.drvfs asks /bin/mount -i to finish a 9P connection. Accept
 * only that very narrow contract, and apply the flags in the syscall. */
static int mount_9p(int argc, char **argv) {
    const char *prefix = (argc == 8 && !strncmp(argv[5], USB "/", strlen(USB) + 1))
        ? USB "/" : VOLUMES "/";
    const size_t size = strlen(prefix);
    if (argc != 8 || strcmp(argv[1], "-i") || strcmp(argv[2], "-t") ||
        strcmp(argv[3], "9p") || strlen(argv[4]) != 2 || argv[4][1] != ':' ||
        strncmp(argv[5], prefix, size) || strcmp(argv[6], "-o") ||
        strspn(argv[5]+size, "0123456789abcdefABCDEF-") != 36 ||
        strlen(argv[5]) != size+36 || strlen(argv[7]) >= 4096)
        return 125;
    unsigned long flags = SAFE;
    char options[4096] = {0};
    char *rest = argv[7], *token;
    while ((token = strsep(&rest, ","))) {
        if (!strcmp(token, "ro")) flags |= MS_RDONLY;
        else if (strcmp(token, "nosuid") && strcmp(token, "noexec") &&
                 strcmp(token, "nodev") && strcmp(token, "rw")) {
            if (options[0]) strcat(options, ",");
            strcat(options, token);
        }
    }
    if (mount(argv[4], argv[5], "9p", flags, options)) fail("mount 9p");
    return 0;
}

int main(int argc, char **argv) {
    if (!strcmp(argv[0], "/bin/mount")) return mount_9p(argc, argv);
    if (argc < 3 || strcmp(argv[1], "--volumes")) {
        fputs("Start Lintel from Windows Terminal or run lintel.exe in Windows.\n", stderr);
        return 125;
    }
    if (geteuid() != 0) { errno = EPERM; fail("WSL mount setup"); }
    umask(0022);
    for (int n = 2; n + 2 < argc && strcmp(argv[n], "--"); n += 3) {
        if (descriptor(argv[n]) && argv[n][3] == 'O') prepare_view(argv[n]);
    }
    if (chdir("/") || unshare(CLONE_NEWNS) ||
        mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL)) fail("private mounts");
    if (mount("tmpfs", VOLUMES, "tmpfs", SAFE, "mode=0755,size=1m")) fail("volumes");
    int i = 2, windows = 0, usb = 0, drives = 0;
    for (; i < argc && strcmp(argv[i], "--"); i += 3) {
        const char *s = argv[i];
        char target[128];
        if (i + 2 >= argc || !descriptor(s) || ++drives > 26) {
            errno = EINVAL;
            fail("invalid drive descriptor");
        }
        if (s[1] == 'W') ++windows;
        if (s[1] == 'T') ++usb;
        snprintf(target, sizeof(target), VOLUMES "/%s", s+4);
        if (mkdir(target, 0755)) fail("volume directory");
        if (s[3] == 'O') {
            char view[128];
            snprintf(view, sizeof(view), VIEWS "/%s", s+4);
            if (mount(view, target, NULL, MS_BIND, NULL)) fail("USB view");
        } else if (!volume(s, target)) {
            fprintf(stderr, "lintel: could not mount %c:\\ in WSL\n", s[0]);
            return 125;
        }
        if (s[1] == 'T') {
            user_data(target, "master");
            user_data(target, "software");
        }
    }
    if (windows != 1 || usb > 1 || i+1 >= argc) { errno = EINVAL; fail("drive list"); }
    bind_readonly("/proc", "/os/the one/drivers/processes", 0);
    bind_readonly("/sys", "/os/the one/drivers/state", 0);
    bind_readonly("/etc/resolv.conf", "/os/etc/resolv.conf", 0);
    for (const char **n = (const char *[]){"null", "zero", "random", "urandom", "tty", NULL}; *n; n++) {
        char src[64], dst[128];
        snprintf(src, sizeof(src), "/dev/%s", *n);
        snprintf(dst, sizeof(dst), "/os/dev/%s", *n);
        bind_readonly(src, dst, 1);
    }
    if (chdir("/os") || chroot(".") || chdir("/") || setgroups(0, NULL)
        || setresgid(1000,1000,1000) || setresuid(1000,1000,1000)
        || prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) fail("enter user session");
    umask(0077);
    if (clearenv() || setenv("HOME", "/master", 1) ||
        setenv("USER", "lintel", 1) || setenv("TERM", "xterm-256color", 1) ||
        setenv("COLORTERM", "truecolor", 1) || setenv("LANG", "C.UTF-8", 1) ||
        setenv("PATH", "/the one/software/python/bin", 1) ||
        setenv("TMPDIR", "/.ephemeral/tmp", 1) ||
        setenv("PYTHONTZPATH", "/the one/resources/zoneinfo", 1) ||
        setenv("WSL_DISTRO_NAME", "Lintel", 1) ||
        setenv("SSL_CERT_FILE", "/the one/settings/network/cacerts.pem", 1)) fail("environment");
    char **args = calloc((size_t)argc + 6, sizeof(char*));
    if (!args) fail("memory");
    args[0] = PYTHON;
    args[1] = "-I";
    args[2] = "-B";
    args[3] = "-S";
    args[4] = ENTRY;
    for (int j = 2; j < argc; ++j) args[j+3] = argv[j];
    execv(PYTHON, args);
    fail("Python for The One OS");
    return 125;
}
