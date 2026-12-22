/* Ausführbare Datei des App-Bundles: startet Resources/start.sh und wartet, bis Vivi beendet ist. Ein echtes Mach-O
 * statt eines Skripts als CFBundleExecutable, damit Signatur (Hardened Runtime) und Notarisierung sauber gelten.
 * Bewusst Kindprozess statt execv: Nur solange dieser signierte Prozess läuft, rechnet macOS die Mikrofon-Anfrage des
 * Python-Fensters Vivi zu (Info.plist, Berechtigung audio-input). VIVI_MIC sagt main.py, dass das so ist. */
#include <errno.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static volatile pid_t child;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

int main(void) {
    char exe[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t size = sizeof exe;
    if (_NSGetExecutablePath(exe, &size) != 0 || !realpath(exe, real)) return 1;
    snprintf(script, sizeof script, "%s/../Resources/start.sh", dirname(real));
    char *args[] = {"/bin/bash", script, NULL};
    setenv("VIVI_MIC", "1", 1);
    pid_t pid;
    if (posix_spawn(&pid, args[0], NULL, NULL, args, environ) != 0) return 1;
    child = pid;
    signal(SIGTERM, forward);
    signal(SIGINT, forward);
    signal(SIGHUP, forward);
    int status;
    while (waitpid(pid, &status, 0) < 0)
        if (errno != EINTR) return 1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
