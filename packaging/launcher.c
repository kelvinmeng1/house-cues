/* The app's main executable. It runs Python inside this process, instead of starting a shell
 * script or a separate interpreter, because macOS ties file permissions to the main executable.
 * With a script there, it denies access to external drives without ever asking the user. */
#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char contents[PATH_MAX];

static const char *inside(const char *relative) {
    static char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/%s", contents, relative);
    return path;
}

int main(int argc, char **argv) {
    char raw[PATH_MAX];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) != 0 || !realpath(raw, contents)) {
        fprintf(stderr, "House Cues: cannot find the app folder\n");
        return 1;
    }
    for (int i = 0; i < 2; i++) *strrchr(contents, '/') = '\0'; /* drop /MacOS/House Cues */

    setenv("PYTHONHOME", inside("Resources/python"), 1);
    setenv("PYTHONPATH", inside("Resources/app"), 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1); /* a written file would break the signature */

    /* Global, because Python's extension modules look its functions up by name. */
    void *python = dlopen(inside("Frameworks/libpython3.13.dylib"), RTLD_NOW | RTLD_GLOBAL);
    int (*run)(int, char **) = python ? (int (*)(int, char **))dlsym(python, "Py_BytesMain") : NULL;
    if (!run) {
        fprintf(stderr, "House Cues: %s\n", dlerror());
        return 1;
    }

    static char *before[] = {"-P", "-m", "housecues"};
    char **args = calloc((size_t)argc + 4, sizeof *args);
    if (!args) return 1;
    args[0] = argv[0];
    memcpy(args + 1, before, sizeof before);
    memcpy(args + 4, argv + 1, (size_t)(argc - 1) * sizeof *args);
    return run(argc + 3, args);
}
