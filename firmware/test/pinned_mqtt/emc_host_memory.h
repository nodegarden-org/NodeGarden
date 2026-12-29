// Host tests only (force-included with -include): the pinned espMqttClient
// refuses a packet allocation when free memory is below EMC_MIN_FREE_MEMORY
// (Packets/Packet.cpp, Packet::_allocate; Config.h defaults it to 16384).
// On the host the library reads free memory as 10^9, so that refusal never
// happens; this makes the threshold a variable the test sets
// (session_harness.h defines it), so the library's own refusal path, which
// makes publish() return 0 on the target, runs unchanged.
#pragma once
extern unsigned long g_emcMinFreeMemory;
#define EMC_MIN_FREE_MEMORY g_emcMinFreeMemory
