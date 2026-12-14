// Lecture Sum app launcher: spawns (not execs) Resources/run.sh and waits, so macOS
// attributes microphone permission to this bundle ("Lecture Sum") for its child processes.
#include <mach-o/dyld.h>
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static volatile pid_t child = 0;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

int main(void) {
    char raw[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t n = sizeof raw;
    if (_NSGetExecutablePath(raw, &n) != 0 || !realpath(raw, real)) return 70;
    // real = <bundle>/Contents/MacOS/LectureSum -> drop two components to reach Contents/
    for (int i = 0; i < 2; i++) {
        char *s = strrchr(real, '/');
        if (!s) return 70;
        *s = 0;
    }
    snprintf(script, sizeof script, "%s/Resources/run.sh", real);

    // Block termination signals until `child` is set, so none can be lost (or hit child == 0).
    sigset_t block, old, none;
    sigemptyset(&block);
    sigaddset(&block, SIGTERM);
    sigaddset(&block, SIGINT);
    sigaddset(&block, SIGHUP);
    sigemptyset(&none);
    sigprocmask(SIG_BLOCK, &block, &old);
    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = forward;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);

    posix_spawnattr_t attr;
    posix_spawnattr_init(&attr);
    posix_spawnattr_setsigmask(&attr, &none);  // the child must not inherit the blocked mask
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSIGMASK);
    char *argv[] = {"/bin/bash", script, NULL};
    pid_t pid;
    if (posix_spawn(&pid, "/bin/bash", NULL, &attr, argv, environ) != 0) return 71;
    child = pid;
    sigprocmask(SIG_SETMASK, &old, NULL);  // pending signals are delivered now
    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno == EINTR) continue;
        return 72;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 1;
}
