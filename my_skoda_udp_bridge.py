import asyncio
import json
from pathlib import Path
from aiohttp import ClientSession, ClientResponseError
from myskoda import MySkoda
import socket
import time
import logging
from logging.handlers import RotatingFileHandler
import platform

# Configure logging (console + rotating file)
log_file_path = Path(__file__).parent / "skoda_monitor.log"
file_handler = RotatingFileHandler(log_file_path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
file_handler.setFormatter(logging.Formatter('[%(asctime)s] %(levelname)s: %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))

console_handler = logging.StreamHandler()
console_handler.setFormatter(logging.Formatter('[%(asctime)s] %(levelname)s: %(message)s', datefmt='%Y-%m-%d %H:%M:%S'))

if platform.system() == "Darwin":
    logging.basicConfig(level=logging.DEBUG, handlers=[console_handler, file_handler])
else:
    logging.basicConfig(level=logging.INFO, handlers=[console_handler, file_handler])
logger = logging.getLogger("SkodaMonitor")

logging.getLogger("myskoda").setLevel(logging.WARNING)

class DropCapabilityFilter(logging.Filter):
    def filter(self, record):
        return "Dropping unknown capabilities:" not in record.getMessage()

for handler in logging.getLogger().handlers:
    handler.addFilter(DropCapabilityFilter())

credentials_path = Path(__file__).parent / "config.json"
with open(credentials_path, "r") as f:
    creds = json.load(f)

USERNAME = creds["username"]
PASSWORD = creds["password"]

try:
    MS_HOST = creds["UDP_receiver_ip"]
    MS_PORT = creds["UDP_receiver_port"]
except:
    MS_HOST = None
    MS_PORT = None

try:
    NODE_RED_HOST = creds["nodered_ip"]
    NODE_RED_PORT = creds["nodered_port"]
except:
    NODE_RED_HOST = None
    NODE_RED_PORT = None

try:
    WAIT = creds["wait"]
except:
    WAIT = 300

if WAIT < 300:
    logger.warning(f"Wait time is set to {WAIT} seconds. Minimum is 300 seconds. Setting to 300 seconds.")
    WAIT = 300

status_path = Path(__file__).parent / "udp_status.json"
if status_path.exists():
    with open(status_path, "r") as f:
        udp_status = json.load(f)
else:
    udp_status = {}

# --- neue flags: charging zusätzlich zu active
active = udp_status.get("active", False)
charging = udp_status.get("charging", False)

if platform.system() == "Darwin" and 0:
    charging = True

initial_counter = 0
fetch_counter = 0
FETCH_COUNTER_MAX = 1_000_000

def update_udp_status(key: str, value):
    global initial_counter, charging, active
    udp_status[key] = value
    with open(status_path, "w") as f:
        json.dump(udp_status, f, indent=2)
    logger.info(f"Status updated: {key} = {value}")

    # interne flags nachziehen
    if key.lower() == "active":
        initial_counter = 0
        active = bool(value)
    elif key.lower() == "charging":
        charging = bool(value)

async def listen_udp_anwesend(host="0.0.0.0", port=None):
    global active, charging, MS_PORT

    if port is None:
        port = MS_PORT + 1 if MS_PORT else 9000

    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((host, port))
    sock.setblocking(False)

    logger.info(f"UDP listener started on {host}:{port} (waiting for 'active/1' or 'charging/1')")

    while True:
        try:
            data, addr = await loop.sock_recvfrom(sock, 1024)
            try:
                message = data.decode().strip()
            except UnicodeDecodeError as e:
                logger.warning(f"Invalid message from {addr}: {data!r} (error: {e})")
                continue

            logger.debug(f"Received UDP from {addr}: {message!r}")

            low = message.lower()

            if low.startswith("active/"):
                value = low.split("/")[-1]
                new_state = value == "1"

                if new_state:
                    if not active:
                        update_udp_status("active", True)
                        logger.info("Active state changed to: True (active/1)")
                    else:
                        update_udp_status("active", True)  # refresh persist + log
                        logger.info("Active state triggered again (active/1) – fast interval restarted.")
                else:
                    if active:
                        update_udp_status("active", False)
                        logger.info("Active state changed to: False (active/0)")
                    else:
                        logger.info("Active state unchanged: False (active/0)")
                continue

            # --- neu: charging/<0|1>
            if low.startswith("charging/"):
                value = low.split("/")[-1]
                new_state = value == "1"

                if new_state:
                    if not charging:
                        update_udp_status("charging", True)
                        logger.info("Charging override enabled: staying permanently in fast interval while active.")
                    else:
                        logger.info("Charging override already enabled (charging/1).")
                else:
                    if charging:
                        update_udp_status("charging", False)
                        logger.info("Charging override disabled: returning to normal fast-then-wait behavior.")
                    else:
                        logger.info("Charging override already disabled (charging/0).")
                continue

            logger.debug(f"Ignored message (no 'active/' or 'charging/' prefix): {message}")

        except Exception as e:
            logger.error(f"Error in UDP listener: {e}")

def normalize_values(obj):
    if isinstance(obj, dict):
        return {k: normalize_values(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [normalize_values(i) for i in obj]
    elif isinstance(obj, bool):
        return int(obj)
    elif obj is None:
        return 0
    elif hasattr(obj, "value"):
        return normalize_values(obj.value)
    elif isinstance(obj, str):
        lower = obj.strip().lower()
        if lower in {"off", "no", "null", "locked", "false", "disconnected"}:
            return 0
        elif lower in {"on", "yes", "closed", "connected", "unlocked", "true"}:
            return 1
        return obj
    else:
        return obj

def send_data_udp(data: dict, host, port):
    message = " ".join(f'"{k}": {v},' for k, v in data.items())
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.sendto(message.encode('utf-8')[:-1], (host, port))
    sock.close()

async def safe_get(getter, label: str, default=None):
    try:
        result = getter()
        return await result if asyncio.iscoroutine(result) else result
    except ClientResponseError as e:
        if e.status == 429:
            logger.warning(f"Rate limit while fetching {label} (429). Waiting 5 minutes...")
            await asyncio.sleep(300)
        else:
            logger.warning(f"Requesting {label} failed: {e}")
        return default
    except Exception as e:
        logger.warning(f"Error fetching {label}: {e}")
        return default

async def main():
    global WAIT, active, charging, fetch_counter

    fetch_counter = 0  # Nur einmal initial setzen
    asyncio.create_task(listen_udp_anwesend())

    while True:
        myskoda = None
        vin = None

        try:
            async with ClientSession() as session:
                myskoda = MySkoda(session)
                logger.info("Connecting to Skoda Connect...")
                try:
                    await asyncio.wait_for(myskoda.connect(USERNAME, PASSWORD), timeout=60)
                    logger.info("Connection established.")
                except asyncio.TimeoutError:
                    logger.error("myskoda.connect() timed out after 30s")
                except Exception:
                    logger.exception("myskoda.connect() failed")

                # Fahrzeug finden
                while True:
                    try:
                        vins = await myskoda.list_vehicle_vins()
                        if vins:
                            vin = vins[0]
                            masked_vin = vin[:8] + "*" * (len(vin) - 8) + vin[-6:]
                            logger.info(f"Vehicle found: {masked_vin}")
                            break
                        else:
                            logger.warning("No vehicle found. Retrying in 5min...")
                            await asyncio.sleep(300)
                    except ClientResponseError as e:
                        if e.status == 429:
                            logger.warning("Rate limit on VIN request (429). Waiting 5 minutes...")
                            await asyncio.sleep(300)
                        else:
                            logger.error(f"VIN fetch error: {e}")
                            await asyncio.sleep(60)
                    except Exception as e:
                        logger.error(f"Unexpected VIN error: {e}")
                        await asyncio.sleep(60)

                while True:
                    # WAIT-MODUS: Kein aktiver Status
                    if not active:
                        logger.info(f"[Paused | Wait Interval] No Active state detected. Waiting {WAIT} seconds.")
                        total_wait = 0
                        while total_wait < WAIT:
                            if active:
                                logger.info("Active state reactivated during wait. Switching to Fast Interval.")
                                break
                            await asyncio.sleep(1)
                            total_wait += 1
                        continue

                    # FAST INTERVALL:
                    # - wenn charging == True: dauerhaft im fast intervall bleiben (solange active == True)
                    # - wenn charging == False: max. 24 zyklen, danach in wait-modus wechseln
                    i = 0
                    while active:
                        fetch_counter += 1
                        if fetch_counter >= FETCH_COUNTER_MAX:
                            fetch_counter = 1
                            logger.warning("Fetch counter overflow – resetting to 1.")

                        mode_note = "Fast Interval (charging override ON)" if charging else f"Fast Interval-{fetch_counter:04}"
                        logger.info(f"[Active | {mode_note}]")

                        try:
                            vehicle = await myskoda.get_vehicle(vin)
                            if vehicle is None:
                                raise Exception("Vehicle object is None")

                            vehicle_data = {
                                "timestamp": int(time.time()),
                                "soc": await safe_get(lambda: vehicle.charging.status.battery.state_of_charge_in_percent, "SOC", 0),
                                "remaining_time_to_fully_charged_in_minutes": await safe_get(lambda: vehicle.charging.status.remaining_time_to_fully_charged_in_minutes, "charging time", 0),
                                "charging_rate_in_kilometers_per_hour": await safe_get(lambda: vehicle.charging.status.charging_rate_in_kilometers_per_hour, "charging rate", 0),
                                "doors_closed": await safe_get(lambda: vehicle.status.overall.doors.value, "doors closed", 0),
                                "doors_locked": await safe_get(lambda: vehicle.status.overall.doors_locked.value, "doors locked", 0),
                                "lights_on": await safe_get(lambda: vehicle.status.overall.lights.value, "lights on", 0),
                                "locked_closed": await safe_get(lambda: vehicle.status.overall.locked.value, "locked", 0),
                                "windows_closed": await safe_get(lambda: vehicle.status.overall.windows.value, "windows closed", 0),
                                "outside_temperature": await safe_get(lambda: vehicle.air_conditioning.outside_temperature.temperature_value, "outside temp", -99),
                                "target_temperature": await safe_get(lambda: vehicle.air_conditioning.target_temperature.temperature_value, "target temp", 0),
                                "charger_connected": await safe_get(lambda: vehicle.air_conditioning.charger_connection_state.value, "charger connected", 0),
                                "charger_locked": await safe_get(lambda: vehicle.air_conditioning.charger_lock_state.value, "charger locked", 0),
                                "air_conditioning": await safe_get(lambda: vehicle.air_conditioning.state.value, "AC state", 0),
                                "seat_heating_activated_front_left": await safe_get(lambda: vehicle.air_conditioning.seat_heating_activated.front_left, "seat heat FL", 0),
                                "seat_heating_activated_front_right": await safe_get(lambda: vehicle.air_conditioning.seat_heating_activated.front_right, "seat heat FR", 0),
                                "estimated_date_time_to_reach_target_temperature": await safe_get(lambda: vehicle.air_conditioning.estimated_date_time_to_reach_target_temperature, "AC ETA", ""),
                                "remaining_km": await safe_get(lambda: vehicle.driving_range.total_range_in_km, "remaining km", 0),
                                "current_soc_in_percent": await safe_get(lambda: vehicle.driving_range.primary_engine_range.current_soc_in_percent, "current soc", 0),
                                "inspection_due_in_days": await safe_get(lambda: vehicle.maintenance.maintenance_report.inspection_due_in_days, "inspection days", 0),
                                "total_km": await safe_get(lambda: vehicle.maintenance.maintenance_report.mileage_in_km, "total km", 0)
                            }

                            vehicle_data = normalize_values(vehicle_data)
                            if MS_HOST:
                                send_data_udp(vehicle_data, MS_HOST, MS_PORT)
                            if NODE_RED_HOST:
                                send_data_udp(vehicle_data, NODE_RED_HOST, NODE_RED_PORT)

                            logger.debug(json.dumps(vehicle_data, indent=2, ensure_ascii=False, sort_keys=True))
                            with open(Path(__file__).parent / "last_vehicle_data.json", "w") as f:
                                json.dump(vehicle_data, f, indent=2, ensure_ascii=False)

                        except ClientResponseError as e:
                            if e.status == 429:
                                logger.warning("Rate limit on vehicle fetch (429). Waiting 5 minutes...")
                                await asyncio.sleep(300)
                                continue
                            else:
                                logger.error(f"ClientResponseError on get_vehicle: {e}")
                                continue
                        except Exception as e:
                            logger.error(f"Error fetching vehicle data: {e}")
                            continue

                        if charging:
                            fast_wait = 120
                        else:
                            fast_wait = 30

                        await asyncio.sleep(fast_wait)

                        # fast-loop beenden, wenn kein charging-override aktiv ist und 24 zyklen erreicht wurden
                        if not charging:
                            i += 1
                            if i >= 24:
                                break

                    # NACH FAST: nur wenn charging-override AUS ist und active noch anliegt, in den wait-modus
                    while active and not charging:
                        fetch_counter += 1
                        if fetch_counter >= FETCH_COUNTER_MAX:
                            fetch_counter = 1
                            logger.warning("Fetch counter overflow – resetting to 1.")

                        logger.info(f"[Active | Wait Interval-{fetch_counter:04}]")

                        try:
                            vehicle = await myskoda.get_vehicle(vin)
                            if vehicle is None:
                                raise Exception("Vehicle object is None")

                            vehicle_data = {
                                "timestamp": int(time.time()),
                                "soc": await safe_get(lambda: vehicle.charging.status.battery.state_of_charge_in_percent, "SOC", 0),
                                "remaining_time_to_fully_charged_in_minutes": await safe_get(lambda: vehicle.charging.status.remaining_time_to_fully_charged_in_minutes, "charging time", 0),
                                "charging_rate_in_kilometers_per_hour": await safe_get(lambda: vehicle.charging.status.charging_rate_in_kilometers_per_hour, "charging rate", 0),
                                "doors_closed": await safe_get(lambda: vehicle.status.overall.doors.value, "doors closed", 0),
                                "doors_locked": await safe_get(lambda: vehicle.status.overall.doors_locked.value, "doors locked", 0),
                                "lights_on": await safe_get(lambda: vehicle.status.overall.lights.value, "lights on", 0),
                                "locked_closed": await safe_get(lambda: vehicle.status.overall.locked.value, "locked", 0),
                                "windows_closed": await safe_get(lambda: vehicle.status.overall.windows.value, "windows closed", 0),
                                "outside_temperature": await safe_get(lambda: vehicle.air_conditioning.outside_temperature.temperature_value, "outside temp", -99),
                                "target_temperature": await safe_get(lambda: vehicle.air_conditioning.target_temperature.temperature_value, "target temp", 0),
                                "charger_connected": await safe_get(lambda: vehicle.air_conditioning.charger_connection_state.value, "charger connected", 0),
                                "charger_locked": await safe_get(lambda: vehicle.air_conditioning.charger_lock_state.value, "charger locked", 0),
                                "air_conditioning": await safe_get(lambda: vehicle.air_conditioning.state.value, "AC state", 0),
                                "seat_heating_activated_front_left": await safe_get(lambda: vehicle.air_conditioning.seat_heating_activated.front_left, "seat heat FL", 0),
                                "seat_heating_activated_front_right": await safe_get(lambda: vehicle.air_conditioning.seat_heating_activated.front_right, "seat heat FR", 0),
                                "estimated_date_time_to_reach_target_temperature": await safe_get(lambda: vehicle.air_conditioning.estimated_date_time_to_reach_target_temperature, "AC ETA", ""),
                                "remaining_km": await safe_get(lambda: vehicle.driving_range.total_range_in_km, "remaining km", 0),
                                "current_soc_in_percent": await safe_get(lambda: vehicle.driving_range.primary_engine_range.current_soc_in_percent, "current soc", 0),
                                "inspection_due_in_days": await safe_get(lambda: vehicle.maintenance.maintenance_report.inspection_due_in_days, "inspection days", 0),
                                "total_km": await safe_get(lambda: vehicle.maintenance.maintenance_report.mileage_in_km, "total km", 0)
                            }

                            vehicle_data = normalize_values(vehicle_data)
                            if MS_HOST:
                                send_data_udp(vehicle_data, MS_HOST, MS_PORT)
                            if NODE_RED_HOST:
                                send_data_udp(vehicle_data, NODE_RED_HOST, NODE_RED_PORT)

                            logger.debug(json.dumps(vehicle_data, indent=2, ensure_ascii=False, sort_keys=True))
                            with open(Path(__file__).parent / "last_vehicle_data.json", "w") as f:
                                json.dump(vehicle_data, f, indent=2, ensure_ascii=False)

                        except ClientResponseError as e:
                            if e.status == 429:
                                logger.warning("Rate limit on vehicle fetch (429). Waiting 5 minutes...")
                                await asyncio.sleep(300)
                                continue
                            else:
                                logger.error(f"ClientResponseError on get_vehicle: {e}")
                                continue
                        except Exception as e:
                            logger.error(f"Error fetching vehicle data in wait mode: {e}")
                            continue

                        await asyncio.sleep(WAIT)

        except KeyboardInterrupt:
            logger.info("\nStopping monitoring...")
            break
        except Exception as outer_e:
            logger.error(f"Connection lost or other error: {outer_e}")
            logger.info("Waiting 5min before retrying...")
            await asyncio.sleep(300)

        try:
            if myskoda:
                await myskoda.disconnect()
                logger.info("Disconnected from Skoda (end of cycle iteration)")
        except Exception as e:
            logger.warning(f"Error during disconnect (at end): {e}")

# Start
asyncio.run(main())