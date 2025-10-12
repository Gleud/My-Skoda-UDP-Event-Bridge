# 🚗 Skoda UDP Bridge

The **Skoda UDP Bridge** reads vehicle data from the Škoda Connect cloud (via the third‑party **myskoda** Python library) and forwards selected values to a UDP receiver (e.g., Node‑RED, Loxone, Home Assistant). It also stores the latest fetched data locally in a JSON file.

> **Core dependency:** This bridge is built on the **myskoda** library, which handles authentication and communication with the official Škoda Connect API.  
> This script focuses on logic, data parsing, adaptive polling, and UDP transmission.

---

## 📂 Project Files

```
.
├── my_scoda_udp_bridge.py          # Main script: fetches data via myskoda, sends UDP updates
├── last_vehicle_data.json          # Cached vehicle data file (auto‑generated)
├── example_config.json             # Example configuration for login & UDP settings
└── VIU_My-Skoda-UDP-Event-Bridge.xml  # Example Loxone Virtual Input for UDP mapping
```

---

## ⚙️ Requirements & Installation

- Python **3.9+**
- Install required packages:
  ```bash
  pip install myskoda
  ```

> UDP sending is done using Python’s built‑in `socket` module (no extra dependency).

---

## 🔧 Configuration

Example `example_config.json`:

```json
{
  "username": "user@example.com",
  "password": "yourpassword",
  "spin": 1234,
  "UDP_receiver_ip": "192.168.1.50",
  "UDP_receiver_port": 1111,
  "fast_interval": 120,
  "slow_interval": 3600,
  "wait": 1200
}
```

### Field explanation
| Key | Description |
|-----|--------------|
| `username` | Your Škoda Connect account email. |
| `password` | Your Škoda Connect password. |
| `spin` | The 4‑digit S‑PIN of your vehicle (integer). |
| `UDP_receiver_ip` | IP address of the target system that receives UDP packets. |
| `UDP_receiver_port` | UDP port of the target system (e.g. Loxone, Node‑RED). |
| `fast_interval` | Polling interval (in seconds) when the car is *active* or *charging*. |
| `slow_interval` | Polling interval (in seconds) when the car is *inactive*. |
| `wait` | Base sleep time between cycles (in seconds) for fallback logic. |

### ⚠️ Important Notice
Implementing the **fast/slow interval logic** is crucial.  
If you **omit these intervals**, the vehicle remains in an *active* state, which:
- keeps the onboard 12 V battery awake and slowly drains it, and  
- increases API requests to **My Škoda**, risking temporary rate‑limits or blocks.  

The script automatically switches between `fast_interval` (when status indicates `'active/1'` or `'charging/1'`) and `slow_interval` for idle periods, minimizing both battery use and API load.

---

## ▶️ How It Works

1. The script authenticates with Škoda Connect via **myskoda**.  
2. Retrieves the current vehicle data.  
3. Saves the latest snapshot to `last_vehicle_data.json`.  
4. Sends relevant key‑value pairs as UDP packets to the configured receiver.  
5. Adapts polling speed based on vehicle state (active / charging → fast, idle → slow).

---

## 🧩 Example of `last_vehicle_data.json`

```json
{
  "timestamp": 1760282422,
  "soc": 64,
  "remaining_time_to_fully_charged_in_minutes": 0,
  "charging_rate_in_kilometers_per_hour": 0.0,
  "doors_closed": 1,
  "doors_locked": 1,
  "lights_on": 0,
  "windows_closed": 1,
  "outside_temperature": 15.0,
  "target_temperature": 22.5,
  "charger_connected": 0,
  "charger_locked": 1,
  "air_conditioning": 0,
  "seat_heating_activated_front_left": 1,
  "seat_heating_activated_front_right": 1,
  "remaining_km": 296,
  "current_soc_in_percent": 64,
  "inspection_due_in_days": 574,
  "total_km": 6952
}
```

---

## 🛰️ UDP Output Syntax

Each parameter is sent as a `KEY=VALUE` pair over UDP.  
Example message:

```
SOC=64
REMAINING_KM=296
OUTSIDE_TEMPERATURE=15.0
CHARGER_CONNECTED=0
DOORS_LOCKED=1
WINDOWS_CLOSED=1
```

### Common Keys
| Key | Description | Example |
|-----|--------------|----------|
| `SOC` | Battery state of charge (%) | `64` |
| `REMAINING_KM` | Remaining range (km) | `296` |
| `OUTSIDE_TEMPERATURE` | Ambient temperature (°C) | `15.0` |
| `CHARGER_CONNECTED` | `1` = connected, `0` = disconnected | `0` |
| `DOORS_LOCKED` | `1` = locked, `0` = unlocked | `1` |
| `WINDOWS_CLOSED` | `1` = all closed, `0` = open | `1` |
| `AIR_CONDITIONING` | `1` = on, `0` = off | `0` |
| `SEAT_HEATING_FL` | Front left seat heating | `1` |
| `SEAT_HEATING_FR` | Front right seat heating | `1` |
| `TOTAL_KM` | Total odometer value | `6952` |

---

## 🧪 Testing UDP Output

Listen on your receiver:
```bash
nc -ul 1111
```
Then run the bridge:
```bash
python3 my_scoda_udp_bridge.py
```
You should see messages like:
```
SOC=64
REMAINING_KM=296
OUTSIDE_TEMPERATURE=15.0
```

---

## 🧱 Integrations

### 🧩 Node‑RED
Use a **UDP‑IN** node and split `msg.payload` lines to map each key/value pair.

## 🧪 Example UDP Input at Loxone Miniserver
To receive events from the **UniFi Protect UDP Event Bridge**, create a new **Virtual UDP Input** in **Loxone Config**.

1. Open **Loxone Config** → *Periphery* → *Virtual Inputs*  
2. Create a new **Virtual UDP Input**  
   - **Sender IP:** IP address of the system running the bridge  
   - **Port:** UDP port configured for your camera in `config.json`
3. Add a new **Virtual Input Command**  
   Example command:  
   ```text
   \i"vehicle": \i\v
   
[📄 Example File (Loxone Config Import UDP Device)](./examples/VIU_My-Skoda-UDP-Event-Bridge.xml)

---

## 🧪 Example UDP Output at Loxone Miniserver
To receive events from the **UniFi Protect UDP Event Bridge**, create a new **Virtual UDP Input** in **Loxone Config**.

1. Open **Loxone Config** → *Periphery* → *Virtual Outputs*  
2. Create a new **Virtual UDP Output**  
   - **Sender IP:** IP address of the system running the bridge  
   - **Port:** UDP port configured for your camera in `config.json`
3. Add a new **Virtual Output Command**  
   Example command:  
   ```text
   ON active/1
   OFF active/0
   
[📄 Example File (Loxone Config Import UDP Device)](./examples/VO_My-Skoda-UDP-Event-Bridge.xml)

---

## 📜 License & Credits

- This script is provided for **personal, non‑commercial use** only.  
- No affiliation with or endorsement by **Škoda Auto a.s.**.  
- **myskoda** library © respective open‑source authors – used under its license.
