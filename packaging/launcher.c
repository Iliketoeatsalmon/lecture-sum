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

    signal(SIGTERM, forward);
    signal(SIGINT, forward);
    char *argv[] = {"/bin/bash", script, NULL};
    pid_t pid;
    if (posix_spawn(&pid, "/bin/bash", NULL, NULL, argv, environ) != 0) return 71;
    child = pid;
    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno == EINTR) continue;
        return 72;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 1;
}
