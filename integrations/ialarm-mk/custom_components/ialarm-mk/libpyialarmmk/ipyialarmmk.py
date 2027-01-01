# Modified 2027-01-01 by LucaXTech project contributors; original notices retained.
# Copyright (C) 2022, ServiceA3
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

from .pyialarmmk import iAlarmMkClient, iAlarmMkPushClient
from .zone_state import flags, named_zones, track_observation, reset_observation
import asyncio
from datetime import datetime, timezone
import logging
from logging import Logger


class iAlarmMkInterface:
    """
    Interface with pyialarmmk library.
    """

    ARMED_AWAY = 0
    DISARMED = 1
    ARMED_STAY = 2
    CANCEL = 3
    TRIGGERED = 4
    ALARM_ARMING = 5
    UNAVAILABLE = 6

    MAX_ZONE_PAGES = 1

    ZONE_NOT_USED = 0
    ZONE_IN_USE = 1 << 0
    ZONE_ALARM = 1 << 1
    ZONE_BYPASS = 1 << 2
    ZONE_FAULT = 1 << 3
    ZONE_LOW_BATTERY = 1 << 4
    ZONE_LOSS = 1 << 5

    IALARMMK_P2P_DEFAULT_PORT = 18034
    IALARMMK_P2P_DEFAULT_HOST = "47.91.74.102"

    def __init__(
        self,
        uid: str,
        pwd: str,
        host: str,
        port: int,
        query_sensor: bool = False,
        hass=None,
        logger: Logger = None,
    ):
        self.threadID = "iAlarmMK-Thread"
        self.host = iAlarmMkInterface.IALARMMK_P2P_DEFAULT_HOST
        self.port = iAlarmMkInterface.IALARMMK_P2P_DEFAULT_PORT
        self.uid = uid
        self.pwd = pwd
        self.query_sensor = query_sensor
        self.zone_pages = []
        self.n_zon_x_pages = 40

        self.ialarmmkClient = iAlarmMkClient(self.host, self.port, self.uid, self.pwd)

        self.callback = None
        self.polling_callback = None
        self.hass = hass
        self.logger = logger or logging.getLogger(__name__)

        self.subscribed = False
        self.pollingActive = False

        self.logger.debug("iAlarm-MK Interface initialized")

        self.sensors = {}
        self.sensor_number = 0
        self.sensors_status = []
        self.last_successful_read = None

        self._get_status()

        if self.query_sensor:
            self._init_sensors()

        # self._get_sensors_status()

    def set_callback(self, callback):
        self.callback = callback

    def set_polling_callback(self, callback):
        self.polling_callback = callback

    async def subscribe(self):
        if self.subscribed:
            return
        self.subscribed = True
        try:
            while True:
                transport = None
                try:
                    loop = asyncio.get_running_loop()
                    lost = loop.create_future()
                    transport, _ = await loop.create_connection(
                        lambda: iAlarmMkPushClient(
                            self.host, self.port, self.uid, self.set_status,
                            loop, lost, self.logger
                        ),
                        self.host, self.port,
                    )
                    try:
                        await asyncio.wait_for(lost, timeout=300)
                    except asyncio.TimeoutError:
                        pass
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self.logger.warning("iAlarm-MK push unavailable; retrying")
                finally:
                    if transport is not None:
                        transport.close()
                await asyncio.sleep(5)
        finally:
            self.subscribed = False

    async def polling(self):
        """Periodically poll the alarm sensors and invoke the polling callback if set.

        This method sleeps for 5 seconds between polls, updates sensor status,
        and calls the polling callback if it is defined.
        """
        self.logger.debug("iAlarm-MK Polling started")
        while True:
            try:
                if self.query_sensor is False:
                    self.logger.debug("iAlarm-MK Polling stopped")
                    return

                await asyncio.sleep(5)

                if self.sensor_number > 0:
                    self._get_sensors_status()
                    if self.polling_callback is not None:
                        self.polling_callback()
                else:
                    self.logger.debug("iAlarm-MK No sensors to poll")
            except:
                self.logger.debug("iAlarm-MK Polling exception")

    async def polling_once(self):
        """Refresh authoritative panel state even when sensors are disabled."""
        return await asyncio.to_thread(self._poll_verified)

    def _poll_verified(self):
        """A complete panel + zone read is required to earn freshness."""
        client = iAlarmMkClient(self.host, self.port, self.uid, self.pwd)
        try:
            client.login()
            result = client.GetAlarmStatus()
            read_at = datetime.now(timezone.utc)
            value = result.get("DevStatus")
            if result.get("Err") != 0 or type(value) is not int or value not in (0, 1, 2, 4, 5):
                raise ValueError("Unverified panel state")
            if self.query_sensor:
                states = client.GetByWay(0)
                if not self.sensors or any(
                    sensor["index"] >= len(states) or flags(states[sensor["index"]]) is None
                    for sensor in self.sensors.values()
                ):
                    raise ValueError("Incomplete configured-zone snapshot")
                for sensor in self.sensors.values():
                    raw = states[sensor["index"]]
                    track_observation(sensor, raw, read_at, self.last_successful_read)
                    sensor["state"] = raw
                self.last_successful_read = read_at
            self.status = value
            return value
        except Exception:
            self.status = self.UNAVAILABLE
            for sensor in self.sensors.values():
                sensor["state"] = None
                reset_observation(sensor)
            raise
        finally:
            client.logout()

    def _get_status(self):
        try:
            self.ialarmmkClient.login()
            self.status = self.ialarmmkClient.GetAlarmStatus().get("DevStatus")
            self.ialarmmkClient.logout()
        except:
            self.status = self.UNAVAILABLE
            pass

    def get_status(self):
        return self.status

    def get_sensors(self):
        return self.sensors

    def _init_sensors(self):
        """Discover named radio and wired zones by absolute panel index."""
        client = iAlarmMkClient(self.host, self.port, self.uid, self.pwd)
        try:
            client.login()
            zones = client.GetZone(0)
            states = client.GetByWay(0)
            self.sensors = named_zones(zones, states)
            self.sensor_number = len(self.sensors)
        except Exception:
            self.logger.warning("iAlarm-MK sensor discovery failed")
            raise
        finally:
            client.logout()

    def _get_sensors_status(self):
        try:
            self.ialarmmkClient.login()
            states = self.ialarmmkClient.GetByWay()
            self.ialarmmkClient.logout()

            for sensor_id, sensor in self.sensors.items():
                self.sensors[sensor_id]["state"] = states[sensor["index"]]
        except:
            self.logger.debug("iAlarm-MK Unable to get sensors status", exc_info=True)
            return None

    def get_sensor_status(self, id):
        try:
            return self.sensors[id]["state"]
        except:
            return None

    def is_sensor_open(self, id):
        state = flags(self.get_sensor_status(id))
        return state["fault"] if state is not None else None

    def set_status(self, status):
        try:
            cid = int(status.get("Cid"))
        except (AttributeError, TypeError, ValueError):
            return
        mapping = {
            1401: self.DISARMED, 1406: self.DISARMED,
            3401: self.ARMED_AWAY, 3441: self.ARMED_STAY,
            **{code: self.TRIGGERED for code in (1100, 1101, 1120, 1131, 1132, 1133, 1134, 1137)},
        }
        if cid not in mapping:
            return
        self.status = mapping[cid]
        if self.callback is not None:
            self.callback(self.status)

    def _command(self, desired):
        client = iAlarmMkClient(self.host, self.port, self.uid, self.pwd)
        try:
            client.login()
            response = client.SetAlarmStatus(desired)
            if not isinstance(response, dict) or response.get("Err") != 0:
                raise ValueError("Panel rejected command")
            report = client.GetAlarmStatus()
            actual = report.get("DevStatus")
            if report.get("Err") != 0 or type(actual) is not int or actual not in (0, 1, 2, 4, 5):
                raise ValueError("Command result unknown")
            self.status = actual
            self._set_status(actual)
            if actual != desired and not (desired == self.ARMED_AWAY and actual == self.ALARM_ARMING):
                raise ValueError("Requested state not confirmed")
        finally:
            client.logout()

    def cancel_alarm(self):
        raise ValueError("Cancel is not exposed by this integration")

    def arm_stay(self):
        self._command(self.ARMED_STAY)

    def disarm(self):
        self._command(self.DISARMED)

    def arm_away(self):
        self._command(self.ARMED_AWAY)

    def _set_status(self, status):
        if self.hass is not None:
            asyncio.run_coroutine_threadsafe(
                self.async_set_status(status), self.hass.loop
            ).result()

    async def async_set_status(self, status):
        self.callback(status)
        pass

    def get_mac(self) -> str:
        self.ialarmmkClient.login()
        network_info = self.ialarmmkClient.GetNet()
        self.ialarmmkClient.logout()
        if network_info is not None:
            mac = network_info.get("Mac", "")

        if mac:
            return mac
        else:
            raise ConnectionError(
                "An error occurred trying to connect to the alarm "
                "system or received an unexpected reply"
            )
