// Host shim: the lwIP 2.1 (ESP-IDF 4.4.7) err_t / ip_addr_t / DNS subset the
// executor's download socket calls (src/ota/ota_exec_esp.cpp). The resolver
// is the fake of test/idf_shim/idf_shim.h: it answers at once, later (its
// callback then runs inside the next tcpip_api_call, as on the tcpip
// thread), never, or fails.
#pragma once

#include <cstdint>

typedef int8_t err_t;
#define ERR_OK 0
#define ERR_MEM -1
#define ERR_INPROGRESS -5
#define ERR_VAL -6
#define ERR_ARG -16

#define IPADDR_TYPE_V4 0U
#define IPADDR_TYPE_V6 6U

struct ip4_addr {
  uint32_t addr;  // network order
};
typedef struct ip_addr {
  union {
    ip4_addr ip4;
    uint32_t ip6[4];
  } u_addr;
  uint8_t type;
} ip_addr_t;

#define IP_IS_V4(ipaddr) (((ipaddr) == nullptr) || ((ipaddr)->type == IPADDR_TYPE_V4))
#define ip_2_ip4(ipaddr) (&((ipaddr)->u_addr.ip4))

#define LWIP_DNS_ADDRTYPE_IPV4 0

typedef void (*dns_found_callback)(const char* name, const ip_addr_t* ipaddr, void* callback_arg);

err_t dns_gethostbyname_addrtype(const char* hostname, ip_addr_t* addr, dns_found_callback found,
                                 void* callback_arg, uint8_t dns_addrtype);
