// Host shim: the lwIP 2.1 (ESP-IDF 4.4.7) BSD-socket subset the executor's
// download socket calls (src/ota/ota_exec_esp.cpp), by its lwip_* names.
// Types and constants are the host's; the calls reach the fake artifact
// server of test/idf_shim/idf_shim.h (IdfShim::dev().http), which also
// records every call that could wait (a select with a timeout, a connect
// on a blocking socket, a send / recv that could block). No network.
#pragma once

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <sys/time.h>

#include <cerrno>
#include <cstddef>

int lwip_socket(int domain, int type, int protocol);
int lwip_fcntl(int s, int cmd, int val);
int lwip_connect(int s, const struct sockaddr* name, socklen_t namelen);
int lwip_select(int maxfdp1, fd_set* readset, fd_set* writeset, fd_set* exceptset, struct timeval* timeout);
int lwip_getsockopt(int s, int level, int optname, void* optval, socklen_t* optlen);
int lwip_send(int s, const void* dataptr, size_t size, int flags);
int lwip_recv(int s, void* mem, size_t len, int flags);
int lwip_close(int s);
