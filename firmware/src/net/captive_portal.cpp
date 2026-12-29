#include "net/captive_portal.h"

#include <DNSServer.h>
#include <WebServer.h>
#include <WiFi.h>

#include "core/logging.h"
#include "net/wifi_manager.h"

namespace {
DNSServer s_dns;
WebServer s_http(80);
bool      s_active = false;
String    s_apName;
String    s_scanOpts;   // cached <option> list of nearby SSIDs
String    s_lastTry;    // SSID currently being attempted (for status display)
IPAddress s_apIP(192, 168, 4, 1);

// Minimal HTML escaping for attribute values.
String esc(const String& in) {
    String o;
    o.reserve(in.length() + 8);
    for (size_t i = 0; i < in.length(); i++) {
        char c = in.charAt(i);
        switch (c) {
            case '&': o += "&amp;";  break;
            case '<': o += "&lt;";   break;
            case '>': o += "&gt;";   break;
            case '"': o += "&quot;"; break;
            default:  o += c;        break;
        }
    }
    return o;
}

void buildScanOptions() {
    s_scanOpts = "";
    int n = WiFi.scanNetworks(/*async=*/false, /*show_hidden=*/false);
    String seen = "\n";
    for (int i = 0; i < n; i++) {
        String ssid = WiFi.SSID(i);
        if (ssid.length() == 0) continue;
        String key = "\n" + ssid + "\n";
        if (seen.indexOf(key) >= 0) continue;  // dedupe
        seen += ssid + "\n";
        s_scanOpts += "<option value=\"" + esc(ssid) + "\">";
    }
    WiFi.scanDelete();
    LOG_I("portal: scan found %d networks", n);
}

String pageHtml() {
    String h;
    h += "<!doctype html><html><head><meta charset=utf-8>";
    h += "<meta name=viewport content=\"width=device-width,initial-scale=1\">";
    h += "<title>NodeGarden Setup</title><style>";
    h += "body{font-family:system-ui,sans-serif;max-width:420px;margin:24px auto;padding:0 16px;color:#1a2b1a}";
    h += "h2{margin:.2em 0}.sub{color:#688;font-size:.9em;margin-top:0}";
    h += "label{display:block;margin:14px 0 4px;font-weight:600}";
    h += "input{width:100%;padding:10px;font-size:16px;border:1px solid #cbd;border-radius:8px;box-sizing:border-box}";
    h += "button{margin-top:18px;width:100%;padding:12px;font-size:16px;border:0;border-radius:8px;background:#2e7d32;color:#fff;font-weight:600}";
    h += "#msg{margin-top:16px;min-height:1.4em}</style></head><body>";
    h += "<h2>NodeGarden Setup</h2>";
    h += "<p class=sub>Node " + esc(s_apName) + "</p>";
    h += "<label>WiFi Network</label>";
    h += "<input id=ssid list=nets placeholder=\"Select or type SSID\" autocomplete=off>";
    h += "<datalist id=nets>" + s_scanOpts + "</datalist>";
    h += "<label>Password</label>";
    h += "<input id=pass type=password autocomplete=off>";
    h += "<button onclick=go()>Connect</button>";
    h += "<p id=msg></p>";
    h += "<script>";
    h += "function go(){var s=ssid.value,p=pass.value;if(!s){msg.innerText='Enter a network.';return;}";
    h += "msg.innerText='Connecting...';";
    h += "fetch('/connect',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},";
    h += "body:'ssid='+encodeURIComponent(s)+'&pass='+encodeURIComponent(p)}).then(poll);}";
    h += "function poll(){fetch('/status').then(r=>r.json()).then(j=>{";
    h += "if(j.connected){msg.innerText='Connected! IP '+j.ip+'. This network will now close.';}";
    h += "else{msg.innerText='Trying '+j.ssid+'... if this persists, check the password.';setTimeout(poll,1500);}";
    h += "}).catch(()=>setTimeout(poll,1500));}";
    h += "</script></body></html>";
    return h;
}

void handleRoot()   { s_http.send(200, "text/html", pageHtml()); }

void handleConnect() {
    String ssid = s_http.arg("ssid");
    String pass = s_http.arg("pass");
    s_lastTry = ssid;
    LOG_I("portal: connect requested ssid=%s", ssid.c_str());
    WifiManager::setCredentials(ssid, pass);
    s_http.send(200, "text/plain", "ok");
}

void handleStatus() {
    bool conn = (WiFi.status() == WL_CONNECTED);
    String j = "{\"connected\":";
    j += conn ? "true" : "false";
    j += ",\"ip\":\"" + WiFi.localIP().toString() + "\"";
    j += ",\"ssid\":\"" + esc(s_lastTry) + "\"}";
    s_http.send(200, "application/json", j);
}

// Anything else -> redirect to the portal (triggers OS captive-portal popup).
void handleNotFound() {
    s_http.sendHeader("Location", "http://192.168.4.1/", true);
    s_http.send(302, "text/plain", "");
}
}  // namespace

void CaptivePortal::start(const String& nodeId) {
    if (s_active) return;
    s_apName = "NodeGarden-" + nodeId;

    WiFi.softAPConfig(s_apIP, s_apIP, IPAddress(255, 255, 255, 0));
    WiFi.softAP(s_apName.c_str());  // open AP
    delay(100);
    LOG_W("portal: AP up '%s' ip=%s", s_apName.c_str(),
          WiFi.softAPIP().toString().c_str());

    buildScanOptions();

    s_dns.start(53, "*", s_apIP);  // resolve every domain to the AP

    s_http.on("/", handleRoot);
    s_http.on("/connect", HTTP_POST, handleConnect);
    s_http.on("/status", handleStatus);
    // Common OS connectivity-check probes -> serve the portal.
    s_http.on("/generate_204", handleNotFound);
    s_http.on("/hotspot-detect.html", handleRoot);
    s_http.on("/ncsi.txt", handleNotFound);
    s_http.onNotFound(handleNotFound);
    s_http.begin();

    s_active = true;
}

void CaptivePortal::tick() {
    if (!s_active) return;
    s_dns.processNextRequest();
    s_http.handleClient();
}

void CaptivePortal::stop() {
    if (!s_active) return;
    s_http.stop();
    s_dns.stop();
    WiFi.softAPdisconnect(true);
    s_active = false;
    LOG_I("portal: torn down");
}

bool CaptivePortal::active() { return s_active; }
