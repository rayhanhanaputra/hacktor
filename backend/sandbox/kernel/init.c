/* PID 1 of the PoC VM: mount the basics, bring up loopback, run /poc as an
 * UNPRIVILEGED user (uid/gid 1000, no supplementary groups), then power off.
 * Running as uid 1000 is the point: a finding only counts if a low-privileged
 * user can trigger it, which is the OpenAI pipeline's validation criterion. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <grp.h>
#include <net/if.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define POC_TIMEOUT_S 150

static void console(void) {
    int fd = open("/dev/console", O_RDWR);
    if (fd >= 0) { dup2(fd, 0); dup2(fd, 1); dup2(fd, 2); if (fd > 2) close(fd); }
}

static void lo_up(void) {
    int s = socket(AF_INET, SOCK_DGRAM, 0);
    struct ifreq r;
    if (s < 0) return;
    memset(&r, 0, sizeof r);
    strcpy(r.ifr_name, "lo");
    if (ioctl(s, SIOCGIFFLAGS, &r) == 0) { r.ifr_flags |= IFF_UP | IFF_RUNNING; ioctl(s, SIOCSIFFLAGS, &r); }
    close(s);
}

int main(void) {
    mount("devtmpfs", "/dev", "devtmpfs", 0, NULL);
    console();
    mount("proc", "/proc", "proc", 0, NULL);
    mount("sysfs", "/sys", "sysfs", 0, NULL);
    mount("tmpfs", "/tmp", "tmpfs", 0, "mode=1777");
    chmod("/poc", 0755);
    lo_up();

    printf("[[HACKTOR_INIT]] running /poc as uid 1000\n");
    fflush(stdout);
    pid_t p = fork();
    if (p == 0) {
        setgroups(0, NULL);
        if (setgid(1000) || setuid(1000)) { perror("drop privileges"); _exit(126); }
        if (chdir("/tmp")) _exit(125);
        char *argv[] = {"/poc", NULL};
        char *envp[] = {"HOME=/tmp", "PATH=/", NULL};
        execve("/poc", argv, envp);
        perror("execve /poc");
        _exit(127);
    }
    int st = 0, done = 0;
    for (int i = 0; i < POC_TIMEOUT_S * 10 && !done; i++) {
        if (waitpid(p, &st, WNOHANG) == p) done = 1; else usleep(100000);
    }
    if (!done) { kill(p, SIGKILL); waitpid(p, &st, 0); printf("[[HACKTOR_POC_TIMEOUT]]\n"); }
    printf("[[HACKTOR_POC_EXIT]] status=%d\n", st);
    fflush(stdout);
    sleep(2); /* let the kernel finish printing any delayed report */
    sync();
    reboot(RB_POWER_OFF);
    return 0;
}
