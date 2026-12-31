# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   fake_omada.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Stand-in for an Omada controller, for tests only. Follows the
#              answers of the Open API of controller 6.4. SECRET in a value
#              must never leave the page's memory. `ignore` makes it say
#              "success" and leave settings out, as real ones can.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import copy

from clients import ApiError

MAIN, IOT, GUEST = "HomeWiFi", "HomeWiFi-IoT", "Visitors"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | ssid | ###
### -------- ###
# A Wi-Fi network the way Omada returns it.
def ssid(key, name, band, vlan, wpa, pmf, **more):
    return {
        "id": key,
        "ssidId": key,
        "name": name,
        "band": band,
        "broadcast": True,
        "deviceType": 1,
        "guestNetEnable": False,
        "enable11r": False,
        "mloEnable": False,
        "hidePwd": False,
        "pmfMode": pmf,
        "security": 3,
        "pskSetting": {
            "versionPsk": wpa,
            "encryptionPsk": 3,
            "gikRekeyPskEnable": False,
            "securityKey": f"SECRET-{key}-password",
        },
        "ssidEnable": True,
        "vlanEnable": vlan is not None,
        "vlanId": vlan,
        "vlanSetting": (
            {"mode": 1, "customConfig": {"customMode": 1, "vlanPoolIds": str(vlan)}}
            if vlan
            else {"mode": 0, "customConfig": {}}
        ),
        "macFilter": {"macFilterEnable": False},
        **more,
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | FakeOmada | ###
### ------------- ###
# The controller, with a small network behind it.
class FakeOmada:
    site = "/sites/s"

    def __init__(self):
        self.ssids = {
            s["id"]: s
            for s in (
                ssid("a", MAIN, 7, None, 4, 2),
                ssid("b", IOT, 1, 20, 2, 3, broadcast=False, enhancedIotConnectivity=True),
                ssid(
                    "c",
                    GUEST,
                    3,
                    30,
                    4,
                    2,
                    guestNetEnable=True,
                    macFilter={"macFilterEnable": True},
                ),
            )
        }
        device = lambda mac, kind, name, ip, **more: {
            "mac": mac,
            "type": kind,
            "name": name,
            "ip": ip,
            "modelName": "EAP770" if kind == "ap" else "ES206X",
            "firmwareVersion": "1.0",
            "status": 1,
            "detailStatus": 14,
            **more,
        }
        self.rows = {
            d["mac"]: d
            for d in (
                device("AA-00-00-00-00-01", "switch", "Main switch", "10.0.10.2", subtype="es"),
                device(
                    "AA-00-00-00-00-02",
                    "ap",
                    "Basement",
                    "10.0.10.6",
                    uplinkDeviceMac="AA-00-00-00-00-01",
                    uplinkDeviceName="Main switch",
                ),
                device(
                    "AA-00-00-00-00-03",
                    "ap",
                    "Upstairs",
                    "10.0.10.7",
                    uplinkDeviceMac="AA-00-00-00-00-01",
                    uplinkDeviceName="Main switch",
                ),
                device(
                    "AA-00-00-00-00-09",
                    "ap",
                    "AA-00-00-00-00-09",
                    "10.0.10.150",
                    status=2,
                    detailStatus=20,
                ),
            )
        }
        self.names = {"all": "All", "iot": "IoT only"}
        self.port_rows = [
            {
                "port": n,
                "name": t,
                "status": 1,
                "profileId": "all",
                "profileOverrideEnable": n == 3,
                "poeMode": 0,
                "lagPort": False,
            }
            for n, t in (
                (1, "Server"),
                (2, "Basement AP"),
                (3, "Upstairs AP"),
                (4, "Spare"),
                (5, "Office PC"),
            )
        ]
        self.people = [
            {
                "mac": "1",
                "name": "Server",
                "ip": "10.0.10.5",
                "switchMac": "AA-00-00-00-00-01",
                "port": 1,
            },
            {
                "mac": "2",
                "name": "Phone",
                "ip": "10.0.10.60",
                "ssid": MAIN,
                "apMac": "AA-00-00-00-00-02",
            },
            {
                "mac": "3",
                "name": "Fan",
                "ip": "10.0.20.51",
                "ssid": IOT,
                "apMac": "AA-00-00-00-00-02",
            },
        ]
        self.radius = [
            {
                "radiusProfileId": "r1",
                "name": "Firewall",
                "authServer": [
                    {
                        "radiusServerIp": "10.0.10.1",
                        "radiusPort": 1812,
                        "radiusPwd": "SECRET-shared",
                    }
                ],
                "radiusAccountingEnable": False,
                "wirelessVlanAssignment": True,
                "coaPassword": "SECRET-coa",
            }
        ]
        self.mac_auth = {
            "enable": True,
            "ssids": [{"ssidId": "a", "ssidName": MAIN}],
            "radiusProfileId": "r1",
            "macFormat": 0,
        }
        self.radio = {
            "radioSetting2g": {
                "radioEnable": True,
                "channel": "6",
                "channelWidth": "2",
                "txPowerLevel": 3,
                "txPower": 14,
            },
            "radioSetting5g": {
                "radioEnable": True,
                "channel": "0",
                "channelWidth": "8",
                "txPowerLevel": 4,
                "txPower": 23,
            },
            "radioSetting5g1": None,
            "radioSetting6g": {"radioEnable": False},
        }
        self.settings = {
            "/roaming": {"roaming": {"fastRoaming": True}},
            "/rate-limit-profiles": [{"name": "Default", "downLimit": 0, "nextExecute": 5}],
            "/ssh": {"sshEnable": False, "somePassword": "SECRET-ssh"},
        }
        self.lights, self.calls, self.ignore, self.adopt_error, self.next_address = (
            {},
            [],
            (),
            0,
            None,
        )

    def pages(self, path):
        end = path.removeprefix(self.site)
        if end == "/devices":
            return copy.deepcopy([d for d in self.rows.values() if d["status"] != 2])
        if end == "/grid/devices/pending":
            return copy.deepcopy([d for d in self.rows.values() if d["status"] == 2])
        if end.endswith("/ssids"):
            return [{"ssidId": k, "name": s["name"]} for k, s in self.ssids.items()]
        if end == "/lan-profiles":
            return [
                {"id": k, "name": n, "nativeNetworkId": "n1", "tagNetworkIds": ["n2"]}
                for k, n in self.names.items()
            ]
        if end == "/lan-networks":
            return [
                {"id": "n1", "name": "Main", "vlan": 1},
                {"id": "n2", "name": "IoT", "vlan": 20},
            ]
        if end == "/clients":
            return copy.deepcopy(self.people)
        raise ApiError("Omada said: not faked " + path)

    def get(self, path):
        end = path.removeprefix(self.site)
        if end == "/wireless-network/wlans":
            return [{"wlanId": "w", "name": "Default"}]
        if "/ssids/" in end:
            return copy.deepcopy(self.ssids[end.rsplit("/", 1)[1]])
        if end.endswith("/load-balance"):
            return {"maxClientsEnable2g": False, "rssiEnable2g": False}
        if end.startswith("/switches/es/") and end.count("/") == 3:
            return {
                "portList": [
                    {**p, "profileName": self.names[p["profileId"]]} for p in self.port_rows
                ]
            }
        if end.endswith("/general-config"):
            mac = end.split("/")[-2]
            return {"name": self.rows[mac]["name"], "ledSetting": self.lights.get(mac, 2)}
        if end == "/profiles/radius":
            return copy.deepcopy(self.radius)
        if end == "/mac-auth":
            return copy.deepcopy(self.mac_auth)
        if end.endswith("/radio-config"):
            return copy.deepcopy(self.radio)
        if end in self.settings:
            return copy.deepcopy(self.settings[end])
        if end.endswith("/adopt-result"):
            return {"adoptErrorCode": self.adopt_error}
        raise ApiError("Omada said: not faked " + path)

    def call(self, method, path, body=None):
        self.calls.append((method, path, copy.deepcopy(body)))
        end, take = path.removeprefix(self.site).split("/")[1:], {
            k: v for k, v in (body or {}).items() if k not in self.ignore
        }
        if end[0] == "wireless-network":
            if method == "POST":
                if any(s["name"] == body["name"] for s in self.ssids.values()):
                    raise ApiError("Omada said: This SSID already exists.")
                key = f"n{len(self.calls)}"
                self.ssids[key] = {**copy.deepcopy(take), "id": key, "ssidId": key}
            elif method == "DELETE":
                del self.ssids[end[2]]
            else:
                s = self.ssids[end[2]]
                s.update(copy.deepcopy(take))
                if end[3] == "basic-config":
                    if body["vlanEnable"] and not body.get("vlanId"):
                        raise ApiError(
                            "Omada said: vlanId should not be null when vlanEnable is true."
                        )
                    if "vlanSetting" in body and body["vlanSetting"]["mode"] == 0:
                        raise ApiError(
                            "Omada said: Cannot set vlanId and customConfig when the mode of "
                            "vlanSetting is 0."
                        )
                    s["vlanId"] = take.get("vlanId")
                    s["vlanSetting"] = take.get("vlanSetting") or (
                        {
                            "mode": 1,
                            "customConfig": {"customMode": 1, "vlanPoolIds": str(s["vlanId"])},
                        }
                        if s["vlanId"]
                        else {"mode": 0, "customConfig": {}}
                    )
        elif end[0] == "devices":
            d = self.rows[end[1]]
            if end[2] == "start-adopt":
                d.update(
                    {"detailStatus": 24} if self.adopt_error else {"status": 1, "detailStatus": 14}
                )
            elif end[2] == "forget":
                d.update(status=2, detailStatus=20)
            elif end[2] == "reboot":
                d["ip"] = self.next_address or d["ip"]
        elif end[-1] == "general-config":
            mac = end[-2]
            self.rows[mac]["name"] = body.get("name", self.rows[mac]["name"])
            self.lights[mac] = body.get("ledSetting", self.lights.get(mac, 2))
        else:
            p = next(p for p in self.port_rows if p["port"] == int(end[3]))
            p.update(take)
