/* Test sandbox only: an unprivileged user namespace forbids setgroups(), which libvirt calls before exec'ing QEMU.
   gcc -shared -fPIC nosetgroups.c -o nosetgroups.so ; LD_PRELOAD it into libvirtd. Never used in production. */
#include <grp.h>
#include <stddef.h>
int setgroups(size_t n, const gid_t *list) { (void)n; (void)list; return 0; }
int initgroups(const char *user, gid_t group) { (void)user; (void)group; return 0; }
