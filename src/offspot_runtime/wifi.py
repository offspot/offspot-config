#!/usr/bin/env python3

"""Tweak WiFi conf, without reconfiguring ap completely"""

import argparse
import pathlib
import re
import sys
from typing import Any

from attrs import define

from offspot_config.constants import (
    HOSTAPD_CONF_PATH,
    LATEST_CONFIG_PATH,
    OFFSPOT_CONFIG_PATH,
)
from offspot_config.utils.yaml import yaml_dump, yaml_load
from offspot_runtime.__about__ import __version__
from offspot_runtime.checks import (
    is_valid_profile,
    is_valid_ssid,
    is_valid_wpa2_passphrase,
)
from offspot_runtime.configlib import (
    Config,
    get_progname,
    succeed,
)

NAME = pathlib.Path(__file__).stem

Config.init(NAME)
logger = Config.logger


class MissingType:
    """Custom type for information not found in source (different than None)"""


Missing = MissingType()  # single value used to check if its missing


@define(kw_only=True, slots=True)
class WifiConf:
    """WiFi config read from different sources (offspot.yaml, hostapd.conf)"""

    profile: str | MissingType = Missing
    ssid: str | MissingType = Missing
    passphrase: str | None | MissingType = Missing

    @property
    def is_complete(self) -> bool:
        """whether all values have been retrieved"""
        return all(
            getattr(self, slot) is not Missing
            for slot in self.__slots__
            if slot[0] != "_"
        )


def read_yaml_config(path: pathlib.Path) -> dict[str, Any]:
    return yaml_load(path.read_text()) or {}


def read_offspot_conf() -> dict[str, Any]:
    return read_yaml_config(OFFSPOT_CONFIG_PATH)


def read_latest_conf() -> dict[str, Any]:
    return read_yaml_config(LATEST_CONFIG_PATH)


def save_offspot_conf(conf: dict[str, Any]):
    OFFSPOT_CONFIG_PATH.write_text("---\n" if not conf else yaml_dump(conf))


def get_wifi_conf_from_offspot_yaml() -> WifiConf:
    """read offspot.yaml for updated-not-applied changes to WiFi conf"""
    conf = WifiConf()
    try:
        yaml_config = read_offspot_conf()
    except Exception as exc:
        logger.error(f"Failed to read offspot config: {exc}")
        logger.exception("Error")
    else:
        ap = yaml_config.get("ap", {})
        conf.profile = ap.get("profile", conf.profile)
        conf.ssid = ap.get("ssid", conf.ssid)
        conf.passphrase = ap.get("passphrase", conf.passphrase)
    return conf


def complete_wifi_conf_from_hostapd(conf: WifiConf) -> WifiConf:
    """read hostapd.conf for actual WiFi params"""
    ssid_re = re.compile(r"^ssid=(?P<value>.+)$")
    passphrase_re = re.compile(r"^wpa_passphrase=(?P<value>.+)$")
    lines = HOSTAPD_CONF_PATH.read_text().splitlines()
    for line in lines:
        if conf.ssid is Missing and (match := ssid_re.match(line)):
            conf.ssid = match.groupdict()["value"]

        if conf.passphrase is Missing and (match := passphrase_re.match(line)):
            conf.passphrase = match.groupdict()["value"]

        if conf.profile is Missing and line.strip() == "hw_mode=g":
            conf.profile = "coverage"

        if conf.profile is Missing and line.strip() == "ieee80211ac=1":
            conf.profile = "perf"

    if conf.passphrase is Missing:
        conf.passphrase = None

    if conf.profile is Missing:
        conf.profile = "coverage"

    return conf


def get_wifi_conf() -> WifiConf:
    """ current WiFi conf from hostapd.conf"""
    return complete_wifi_conf_from_hostapd(WifiConf())


def main(
    profile: str | None = None,
    ssid: str | None = None,
    open: bool | None = None,
    passphrase: str | None = None,
    status: bool = False,
) -> int:
    if status:
        return display_status()

    if all((profile is None, ssid is None, open is None, passphrase is None)):
        return succeed("No change requested.")

    message = "Configuring WiFi for:\n"
    if profile is not None:
        message += f"- {profile=}\n"
    if ssid is not None:
        message += f"- {ssid=}\n"
    if open is not None:
        message += f"- {open=}\n"
    if passphrase is not None:
        message += f"- {passphrase=}\n"
    logger.info(message)

    latest = read_latest_conf()
    config = read_offspot_conf()
    ap = config.get("ap", latest.get("ap", {}))
    if ssid is not None:
        ap["ssid"] = ssid
    if profile is not None:
        ap["profile"] = profile
    if open is not None:
        ap["passphrase"] = None if open else passphrase
    config["ap"] = ap
    save_offspot_conf(config)

    print("Note: you'll have to reboot or restart offspot-runtime.service")

    return succeed("New WiFi config request written successfuly.")


def display_status():
    wifi_conf = get_wifi_conf()
    message = (
        "Current WiFi config:\n\n"
        f"Profile: {wifi_conf.profile!s}\n"
        f"SSID: {wifi_conf.ssid!s}\n"
        f"Passphrase: {str(wifi_conf.passphrase) if wifi_conf.passphrase else '- (Open)'}"
    )
    print(message)
    print(
        "\n"
        "Note: config read from hostapd.conf, "
        "might not have been applied, changes requested in offspot.yaml not shown"
    )
    return succeed("")


def entrypoint():

    def profile(text: str) -> str:
        valid = is_valid_profile(text)
        if not valid:
            raise ValueError(valid.help_text)
        return text

    def passphrase(text: str) -> str:
        valid = is_valid_wpa2_passphrase(text)
        if not valid:
            raise ValueError(valid.help_text)
        return text

    def ssid(text: str) -> str:
        valid = is_valid_ssid(text)
        if not valid:
            raise ValueError(valid.help_text)
        return text

    parser = argparse.ArgumentParser(
        prog=get_progname(), description="Tweak WiFi configuration"
    )
    parser.add_argument("-V", "--version", action="version", version=__version__)
    parser.add_argument("--status", action="store_true", help="Display current config")
    parser.add_argument("--debug", action="store_true", dest="debug")

    parser.add_argument(
        "--profile", dest="profile", type=profile, choices=("perf", "coverage")
    )
    parser.add_argument(
        "--ssid", dest="ssid", type=ssid, help="Name of the WiFi network"
    )

    group = parser.add_argument_group("Network Access")
    egroup = group.add_mutually_exclusive_group()
    egroup.add_argument(
        "--passphrase",
        dest="passphrase",
        type=passphrase,
        help="New passphrase for network",
    )
    egroup.add_argument(
        "--open",
        action="store_true",
        dest="open",
        help="Makes network password-less",
        default=None,
    )

    kwargs = dict(parser.parse_args()._get_kwargs())

    Config.set_debug(enabled=kwargs.pop("debug", False))

    try:
        sys.exit(main(**kwargs))
    except Exception as exc:
        if Config.debug:
            logger.exception("Error")
        else:
            logger.error(exc)
        sys.exit(1)


if __name__ == "__main__":
    sys.exit(entrypoint())
