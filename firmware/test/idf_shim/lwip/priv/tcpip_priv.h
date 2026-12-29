// Host shim: lwIP's tcpip_api_call (ESP-IDF 4.4.7, LWIP_TCPIP_CORE_LOCKING
// off). The shim has no tcpip thread: the call first delivers any due DNS
// callback (as the thread would have), then runs `fn` and returns its err.
#pragma once

#include "lwip/dns.h"

struct tcpip_api_call_data {
  err_t err;
};
typedef err_t (*tcpip_api_call_fn)(struct tcpip_api_call_data* call);
err_t tcpip_api_call(tcpip_api_call_fn fn, struct tcpip_api_call_data* call);
