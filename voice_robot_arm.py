import json
import os
import tkinter as tk
from tkinter import ttk, scrolledtext, simpledialog, messagebox
import threading
import queue
import time
import serial
import random
from datetime import datetime
import sounddevice as sd
from scipy.io.wavfile import write
import speech_recognition as sr
from llama_cpp import Llama

# =====================
# CONFIGURATION
# =====================
LLAMA_MODEL_PATH = "models/tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf"
OBJECTS_INITIAL_FILE = "objects_initial_positions.json"
SURFACES_FILE = "surface_positions.json"
WAYPOINTS_FILE = "surface_waypoints.json"
OBJECTS_CURRENT_FILE = "objects_current_positions.json"
MOVEMENT_HISTORY_FILE = "movement_history.json"
HOME = [90, 150, 180, 40]

# =====================
# SERIAL CONNECTION
# =====================
try:
    ser = serial.Serial("COM3", 115200, timeout=1)
    time.sleep(2)
    print(f"✓ Arduino connected: {ser.readline().decode().strip()}")
    SERIAL_AVAILABLE = True
except:
    print("⚠ Arduino not connected")
    ser = None
    SERIAL_AVAILABLE = False

# =====================
# INITIALIZE FILES
# =====================
def init_data_files():
    for f in [OBJECTS_INITIAL_FILE, SURFACES_FILE, WAYPOINTS_FILE]:
        if not os.path.exists(f):
            with open(f, "w") as file:
                json.dump({}, file, indent=4)

    with open(OBJECTS_INITIAL_FILE) as f:
        initial = json.load(f)
    with open(OBJECTS_CURRENT_FILE, "w") as f:
        json.dump(initial, f, indent=4)
    with open(MOVEMENT_HISTORY_FILE, "w") as f:
        json.dump([], f, indent=4)

init_data_files()

# =====================
# LOAD LLAMA
# =====================
print("Loading Llama...")
try:
    llm = Llama(model_path=LLAMA_MODEL_PATH, n_ctx=2048, n_threads=4, n_gpu_layers=0)
    print("✓ Llama loaded")
except Exception as e:
    print(f"❌ Llama error: {e}")
    exit(1)

# =====================
# GLOBALS
# =====================
command_queue = queue.Queue()
magnet_state = False

# =====================
# SEND SERVOS
# =====================
def send_servos(a1, a2, a3, a4, magnet=0):
    if SERIAL_AVAILABLE and ser:
        ser.write(f"J {a1} {a2} {a3} {a4} {magnet}\n".encode())
        ser.readline()

# =====================
# VOICE RECOGNIZER
# =====================
class VoiceRecognizer:
    def __init__(self):
        self.recognizer = sr.Recognizer()
        self.sample_rate = 16000
        self.temp_file = "temp_audio.wav"

    def record_audio(self, duration=5):
        log_text(f"🎤 Recording {duration}s...")
        recording = sd.rec(int(duration * self.sample_rate), samplerate=self.sample_rate, channels=1, dtype='int16')
        sd.wait()
        write(self.temp_file, self.sample_rate, recording)
        log_text("✓ Recording complete")
        return self.temp_file

    def recognize_from_file(self, audio_file):
        try:
            with sr.AudioFile(audio_file) as source:
                audio = self.recognizer.record(source)
                return self.recognizer.recognize_google(audio)
        except:
            log_text("❌ Recognition failed")
            return None

# =====================
# LLAMA PARSER
# =====================
class ObjectManipulationParser:
    def __init__(self, llm_model):
        self.llm = llm_model

    def parse(self, command_text):
        with open(OBJECTS_CURRENT_FILE) as f:
            objects = json.load(f)
        with open(SURFACES_FILE) as f:
            surfaces = json.load(f)

        prompt = f"""Command: {command_text}
Objects: {", ".join(objects.keys())}
Surfaces: {", ".join(surfaces.keys())}
Extract object and surface (ignore numbers).
JSON:"""

        try:
            response = self.llm(prompt, max_tokens=60, temperature=0.0, stop=["\n"])
            text = response["choices"][0]["text"].strip()
            if "{" in text:
                parsed = json.loads(text[text.index("{"):text.rindex("}")+1])
                if "object" in parsed and "surface" in parsed:
                    return parsed
        except:
            pass

        return self.fallback_parse(command_text, objects, surfaces)

    def fallback_parse(self, cmd, objects, surfaces):
        cmd = cmd.lower()
        obj = next((o for o in objects if o in cmd), None)
        surf = next((s for s in surfaces if s in cmd), None)
        return {"object": obj, "surface": surf} if obj and surf else None

# =====================
# HELPER FUNCTIONS
# =====================
def resolve_location(location_ref, surfaces):
    """Convert 'floor 1' reference to actual angles"""
    parts = location_ref.split()
    if len(parts) != 2:
        return None
    surface_name, spot_num = parts[0], parts[1]
    if surface_name in surfaces and spot_num in surfaces[surface_name]:
        return surfaces[surface_name][spot_num]
    return None

def get_random_free_position(surface_name):
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)
    with open(OBJECTS_CURRENT_FILE) as f:
        objects = json.load(f)

    if surface_name not in surfaces:
        return None

    spots = surfaces[surface_name]

    # Find occupied spots - objects stored as "surface_name spot_num"
    occupied = set()
    for obj, location_ref in objects.items():
        parts = location_ref.split()
        if len(parts) == 2 and parts[0] == surface_name:
            occupied.add(parts[1])

    free = [num for num in spots if num not in occupied]

    if not free:
        return None

    chosen_num = random.choice(free)
    return spots[chosen_num], f"{surface_name} {chosen_num}"

def log_text(msg):
    log_box.insert(tk.END, msg + "\n")
    log_box.see(tk.END)

# =====================
# PICK AND PLACE
# =====================
def execute_pick_and_place(obj, surface_name):
    # ALWAYS reload files fresh to get latest values
    with open(OBJECTS_CURRENT_FILE) as f:
        objects = json.load(f)
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)

    if obj not in objects or surface_name not in surfaces:
        log_text(f"❌ Invalid object or surface")
        return

    # Resolve object's current position
    obj_location_ref = objects[obj]
    obj_pos = resolve_location(obj_location_ref, surfaces)
    if not obj_pos:
        log_text(f"❌ Cannot resolve object position: {obj_location_ref}")
        return

    # Get object's current surface name
    obj_surface = obj_location_ref.split()[0]

    # Get random free spot on destination surface
    dest_result = get_random_free_position(surface_name)
    if not dest_result:
        log_text(f"❌ No free spots on {surface_name}")
        return

    dest_pos, dest_ref = dest_result

    # RELOAD waypoints FRESH every time (so edits take effect immediately)
    with open(WAYPOINTS_FILE) as f:
        waypoints = json.load(f)

    # Check if surfaces have waypoints
    obj_has_wp = obj_surface in waypoints
    dest_has_wp = surface_name in waypoints

    log_text(f"\n✅ PICK & PLACE: {obj} ({obj_location_ref}) → {dest_ref}")
    if obj_has_wp:
        log_text(f"🛣️ Using waypoints for PICK from {obj_surface}")
    if dest_has_wp:
        log_text(f"🛣️ Using waypoints for PLACE to {surface_name}")

    def send(a1, a2, a3, a4, mag, name):
        if SERIAL_AVAILABLE and ser:
            ser.write(f"J {a1} {a2} {a3} {a4} {mag}\n".encode())
            log_text(f"→ {name}: B={a1} S={a2} E={a3} W={a4} {'🧲' if mag else '⭕'}")
            ser.readline()
        else:
            log_text(f"→ [Sim] {name}: B={a1} S={a2} E={a3} W={a4} {'🧲' if mag else '⭕'}")
        time.sleep(1)

    # Step 1: Go HOME
    log_text("🏠 Step 1: HOME")
    send(HOME[0], HOME[1], HOME[2], HOME[3], 0, "HOME")

    # Step 2: PICK SEQUENCE
    log_text(f"📦 Step 2: PICK from {obj_location_ref}")

    if obj_has_wp:
        # RELOAD waypoints to get latest lift_shoulder value
        with open(WAYPOINTS_FILE) as f:
            waypoints = json.load(f)
        wp = waypoints[obj_surface]['approach']
        lift_sh = waypoints[obj_surface].get('lift_shoulder', 160)

        log_text(f"🛣️ Using lift_shoulder={lift_sh}° for {obj_surface}")

        # 2a: HOME → WAYPOINT (move base first, then rest)
        send(wp['base'], HOME[1], HOME[2], HOME[3], 0, "Base→Waypoint")
        send(wp['base'], wp['shoulder'], wp['elbow'], wp['wrist'], 0, "WAYPOINT-Entry")

        # 2b: Rotate base to object (align)
        send(obj_pos['base'], wp['shoulder'], wp['elbow'], wp['wrist'], 0, "ALIGN-Base")

        # 2c: Lower shoulder to object (descend)
        send(obj_pos['base'], obj_pos['shoulder'], obj_pos['elbow'], obj_pos['wrist'], 0, "DESCEND")

        # 2d: Magnet ON
        send(obj_pos['base'], obj_pos['shoulder'], obj_pos['elbow'], obj_pos['wrist'], 1, "GRAB")

        # 2e: Raise shoulder to waypoint height (ascend)
        send(obj_pos['base'], lift_sh, obj_pos['elbow'], obj_pos['wrist'], 1, "ASCEND")

        # 2f: Rotate base to waypoint entry (retract)
        send(wp['base'], lift_sh, wp['elbow'], wp['wrist'], 1, "WAYPOINT-Exit")

        # 2g: WAYPOINT → HOME (move S/E/W first, then base)
        send(wp['base'], HOME[1], HOME[2], HOME[3], 1, "Waypoint→Base")
        send(HOME[0], HOME[1], HOME[2], HOME[3], 1, "HOME")
    else:
        # No waypoints - direct pick
        send(obj_pos['base'], obj_pos['shoulder'], obj_pos['elbow'], obj_pos['wrist'], 0, "PICK")
        send(obj_pos['base'], obj_pos['shoulder'], obj_pos['elbow'], obj_pos['wrist'], 1, "GRAB")
        send(HOME[0], HOME[1], HOME[2], HOME[3], 1, "HOME")

    # Step 3: Already at HOME (carrying object)
    log_text("🏠 Step 3: HOME (with object)")

    # Step 4: PLACE SEQUENCE
    log_text(f"📍 Step 4: PLACE to {dest_ref}")

    if dest_has_wp:
        # RELOAD waypoints to get latest lift_shoulder value
        with open(WAYPOINTS_FILE) as f:
            waypoints = json.load(f)
        wp = waypoints[surface_name]['approach']
        lift_sh = waypoints[surface_name].get('lift_shoulder', 160)

        log_text(f"🛣️ Using lift_shoulder={lift_sh}° for {surface_name}")

        # 4a: HOME → WAYPOINT (move base first, then rest)
        send(wp['base'], HOME[1], HOME[2], HOME[3], 1, "Base→Waypoint")
        send(wp['base'], wp['shoulder'], wp['elbow'], wp['wrist'], 1, "WAYPOINT-Entry")

        # 4b: Rotate base to target spot (align)
        send(dest_pos['base'], wp['shoulder'], wp['elbow'], wp['wrist'], 1, "ALIGN-Base")

        # 4c: Lower shoulder to target spot (descend)
        send(dest_pos['base'], dest_pos['shoulder'], dest_pos['elbow'], dest_pos['wrist'], 1, "DESCEND")

        # 4d: Magnet OFF
        send(dest_pos['base'], dest_pos['shoulder'], dest_pos['elbow'], dest_pos['wrist'], 0, "RELEASE")

        # 4e: Raise shoulder to waypoint height (ascend)
        send(dest_pos['base'], lift_sh, dest_pos['elbow'], dest_pos['wrist'], 0, "ASCEND")

        # 4f: Rotate base to waypoint entry (retract)
        send(wp['base'], lift_sh, wp['elbow'], wp['wrist'], 0, "WAYPOINT-Exit")

        # 4g: WAYPOINT → HOME (move S/E/W first, then base)
        send(wp['base'], HOME[1], HOME[2], HOME[3], 0, "Waypoint→Base")
        send(HOME[0], HOME[1], HOME[2], HOME[3], 0, "HOME")
    else:
        # No waypoints - direct place
        send(dest_pos['base'], dest_pos['shoulder'], dest_pos['elbow'], dest_pos['wrist'], 1, "PLACE")
        send(dest_pos['base'], dest_pos['shoulder'], dest_pos['elbow'], dest_pos['wrist'], 0, "RELEASE")
        send(HOME[0], HOME[1], HOME[2], HOME[3], 0, "HOME")

    # Step 5: Already at HOME (empty)
    log_text("🏠 Step 5: HOME (empty)")

    # Update object location
    objects[obj] = dest_ref
    with open(OBJECTS_CURRENT_FILE, "w") as f:
        json.dump(objects, f, indent=4)

    with open(MOVEMENT_HISTORY_FILE) as f:
        history = json.load(f)
    history.append({"timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "object": obj, "from": obj_location_ref, "to": dest_ref})
    with open(MOVEMENT_HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=4)

    log_text(f"✅ Complete: {obj} now at {dest_ref}\n{'='*60}")

def execute_command(cmd):
    if not cmd:
        return
    threading.Thread(target=execute_pick_and_place, args=(cmd.get("object"), cmd.get("surface")), daemon=True).start()

def command_processor_thread():
    parser = ObjectManipulationParser(llm)
    while True:
        try:
            text = command_queue.get(timeout=1)
            log_text(f"⚙️ Processing...")
            execute_command(parser.parse(text))
        except queue.Empty:
            continue

# =====================
# VOICE RECORDING
# =====================
recognizer = VoiceRecognizer()

def record_and_process():
    try:
        record_btn.config(state="disabled", text="🔴 Recording...")
        root.update()
        audio = recognizer.record_audio(5)
        log_text("⚙️ Recognizing...")
        text = recognizer.recognize_from_file(audio)
        if text:
            log_text(f"🎤 '{text}'")
            command_queue.put(text)
    except Exception as e:
        log_text(f"❌ {e}")
    finally:
        record_btn.config(state="normal", text="🎤 Record Command (5s)")

def start_recording():
    threading.Thread(target=record_and_process, daemon=True).start()

# =====================
# GUI FUNCTIONS
# =====================
def slider_changed(val):
    send_servos(s1.get(), s2.get(), s3.get(), s4.get(), 1 if magnet_state else 0)

def go_home():
    s1.set(HOME[0]); s2.set(HOME[1]); s3.set(HOME[2]); s4.set(HOME[3])
    send_servos(HOME[0], HOME[1], HOME[2], HOME[3], 1 if magnet_state else 0)
    log_text("✅ HOME")

def toggle_magnet():
    global magnet_state
    magnet_state = not magnet_state
    send_servos(s1.get(), s2.get(), s3.get(), s4.get(), 1 if magnet_state else 0)
    magnet_btn.config(text=f"{'🧲 ON' if magnet_state else '⭕ OFF'}",
                      style="Magnet.TButton" if magnet_state else "TButton")
    log_text(f"{'🧲 ON' if magnet_state else '⭕ OFF'}")

def save_object_position():
    name = simpledialog.askstring("Save Object", "Object name:")
    if not name:
        return

    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)

    if not surfaces:
        log_text("❌ No surfaces saved yet. Create surfaces first!")
        return

    # Ask which surface this object is on
    surface_name = simpledialog.askstring("Object Surface",
                                          f"Which surface is '{name}' on?\nAvailable: {', '.join(surfaces.keys())}")
    if not surface_name or surface_name not in surfaces:
        log_text("❌ Invalid surface")
        return

    # Ask which spot number
    spots = surfaces[surface_name]
    spot_num = simpledialog.askstring("Spot Number",
                                      f"Which spot on '{surface_name}'?\nAvailable: {', '.join(spots.keys())}")
    if not spot_num or spot_num not in spots:
        log_text("❌ Invalid spot")
        return

    # Save as "surface_name spot_num" reference
    location_ref = f"{surface_name} {spot_num}"

    for file in [OBJECTS_INITIAL_FILE, OBJECTS_CURRENT_FILE]:
        with open(file) as f:
            data = json.load(f)
        data[name] = location_ref
        with open(file, "w") as f:
            json.dump(data, f, indent=4)

    log_text(f"✅ Saved object '{name}' at {location_ref}")

def save_surface_position():
    name = simpledialog.askstring("Save Surface", "Surface name:")
    if not name:
        return
    pos = {"base": s1.get(), "shoulder": s2.get(), "elbow": s3.get(), "wrist": s4.get()}
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)
    if name not in surfaces:
        surfaces[name] = {}
    nums = [int(n) for n in surfaces[name].keys()] if surfaces[name] else []
    next_num = str(max(nums) + 1 if nums else 1)
    surfaces[name][next_num] = pos
    with open(SURFACES_FILE, "w") as f:
        json.dump(surfaces, f, indent=4)
    log_text(f"✅ Saved {name} spot #{next_num}")

def load_surface_position():
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)
    if not surfaces:
        log_text("❌ No surfaces")
        return
    name = simpledialog.askstring("Load Surface", f"Surfaces: {', '.join(surfaces.keys())}\nName:")
    if not name or name not in surfaces:
        return
    num = simpledialog.askstring("Spot", f"Spots: {', '.join(surfaces[name].keys())}\nNumber:")
    if not num or num not in surfaces[name]:
        return
    pos = surfaces[name][num]
    s1.set(pos['base']); s2.set(pos['shoulder']); s3.set(pos['elbow']); s4.set(pos['wrist'])
    send_servos(pos['base'], pos['shoulder'], pos['elbow'], pos['wrist'], 1 if magnet_state else 0)
    log_text(f"✅ Loaded {name} #{num}")

def show_objects():
    with open(OBJECTS_INITIAL_FILE) as f:
        initial = json.load(f)
    with open(OBJECTS_CURRENT_FILE) as f:
        current = json.load(f)
    log_text("="*60 + "\n📦 OBJECTS:")
    for obj in initial:
        init_loc = initial[obj]
        curr_loc = current.get(obj, init_loc)
        moved = "⚠️ MOVED" if curr_loc != init_loc else "✓"
        log_text(f"   {obj}:")
        log_text(f"      Initial: {init_loc}")
        if curr_loc != init_loc:
            log_text(f"      Current: {curr_loc} {moved}")
    log_text("="*60)

def show_surfaces():
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)
    with open(WAYPOINTS_FILE) as f:
        waypoints = json.load(f)
    log_text("="*60 + "\n🎯 SURFACES:")
    for name, spots in surfaces.items():
        wp = " 🛣️" if name in waypoints else ""
        log_text(f"   {name}: {len(spots)} spot(s){wp}")
    log_text("="*60)

def show_history():
    with open(MOVEMENT_HISTORY_FILE) as f:
        history = json.load(f)
    log_text("="*60 + "\n📜 HISTORY:")
    for i, m in enumerate(history, 1):
        log_text(f"   {i}. [{m['timestamp']}] {m['object']}: {m['from']} → {m['to']}")
    log_text("="*60)

def edit_waypoints():
    """Edit obstacle avoidance waypoints for a surface - with dropdown"""
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)

    if not surfaces:
        log_text("❌ No surfaces saved yet. Create surfaces first!")
        return

    # Create dropdown window
    dialog = tk.Toplevel(root)
    dialog.title("Edit Waypoints")
    dialog.geometry("350x150")
    dialog.transient(root)
    dialog.grab_set()

    result = {"surface": None}

    ttk.Label(dialog, text="Select Surface:", font=("Arial", 10, "bold")).pack(pady=20)
    surf_var = tk.StringVar()
    surf_combo = ttk.Combobox(dialog, textvariable=surf_var, values=list(surfaces.keys()), state="readonly", width=30)
    surf_combo.pack(pady=5)
    if surfaces:
        surf_combo.current(0)

    def on_ok():
        result["surface"] = surf_var.get()
        dialog.destroy()

    def on_cancel():
        dialog.destroy()

    btn_frame = ttk.Frame(dialog)
    btn_frame.pack(pady=20)
    ttk.Button(btn_frame, text="Continue", command=on_ok, width=15).pack(side="left", padx=5)
    ttk.Button(btn_frame, text="Cancel", command=on_cancel, width=15).pack(side="left", padx=5)

    dialog.wait_window()

    if not result["surface"]:
        return

    surface_name = result["surface"]

    if surface_name not in surfaces:
        log_text(f"❌ Surface '{surface_name}' not found")
        return

    with open(WAYPOINTS_FILE) as f:
        waypoints = json.load(f)

    log_text(f"\n🛣️ WAYPOINTS FOR: {surface_name}")
    if not messagebox.askokcancel("Step 1", f"Position at APPROACH waypoint for '{surface_name}'\n\nClick OK to save"):
        log_text("❌ Cancelled")
        return

    approach = {"base": s1.get(), "shoulder": s2.get(), "elbow": s3.get(), "wrist": s4.get()}
    log_text(f"✅ Approach saved")

    lift = simpledialog.askinteger("Step 2", f"Lift SHOULDER angle for '{surface_name}':", initialvalue=160, minvalue=0, maxvalue=180)
    if lift is None:
        log_text("❌ Cancelled")
        return

    waypoints[surface_name] = {"approach": approach, "lift_shoulder": lift}
    with open(WAYPOINTS_FILE, "w") as f:
        json.dump(waypoints, f, indent=4)

    log_text(f"✅ Waypoints saved for '{surface_name}'\n{'='*60}")

def reset_positions():
    if messagebox.askyesno("Reset", "Reset all objects?"):
        with open(OBJECTS_INITIAL_FILE) as f:
            initial = json.load(f)
        with open(OBJECTS_CURRENT_FILE, "w") as f:
            json.dump(initial, f, indent=4)
        log_text("✅ Reset")

def manual_pick_and_place():
    """Manual pick and place without voice command - with dropdowns"""
    with open(OBJECTS_CURRENT_FILE) as f:
        objects = json.load(f)
    with open(SURFACES_FILE) as f:
        surfaces = json.load(f)

    if not objects:
        log_text("❌ No objects saved")
        return

    if not surfaces:
        log_text("❌ No surfaces saved")
        return

    # Create dropdown window
    dialog = tk.Toplevel(root)
    dialog.title("Manual Pick & Place")
    dialog.geometry("350x250")
    dialog.transient(root)
    dialog.grab_set()

    result = {"object": None, "surface": None}

    ttk.Label(dialog, text="Select Object:", font=("Arial", 10, "bold")).pack(pady=10)
    obj_var = tk.StringVar()
    obj_combo = ttk.Combobox(dialog, textvariable=obj_var, values=list(objects.keys()), state="readonly", width=30)
    obj_combo.pack(pady=5)
    if objects:
        obj_combo.current(0)

    ttk.Label(dialog, text="Select Destination Surface:", font=("Arial", 10, "bold")).pack(pady=10)
    surf_var = tk.StringVar()
    surf_combo = ttk.Combobox(dialog, textvariable=surf_var, values=list(surfaces.keys()), state="readonly", width=30)
    surf_combo.pack(pady=5)
    if surfaces:
        surf_combo.current(0)

    def on_ok():
        result["object"] = obj_var.get()
        result["surface"] = surf_var.get()
        dialog.destroy()

    def on_cancel():
        dialog.destroy()

    btn_frame = ttk.Frame(dialog)
    btn_frame.pack(pady=20)
    ttk.Button(btn_frame, text="▶ Execute", command=on_ok, width=15).pack(side="left", padx=5)
    ttk.Button(btn_frame, text="Cancel", command=on_cancel, width=15).pack(side="left", padx=5)

    dialog.wait_window()

    if not result["object"] or not result["surface"]:
        return

    obj_name = result["object"]
    dest_surface = result["surface"]

    log_text(f"\n🤖 MANUAL PICK & PLACE: {obj_name} → {dest_surface}")

    # Execute pick and place in separate thread
    threading.Thread(target=execute_pick_and_place, args=(obj_name, dest_surface), daemon=True).start()

def quit_application():
    if messagebox.askyesno("Quit", "Quit? (clears temp data)"):
        with open(OBJECTS_CURRENT_FILE, "w") as f:
            json.dump({}, f)
        with open(MOVEMENT_HISTORY_FILE, "w") as f:
            json.dump([], f)
        if SERIAL_AVAILABLE and ser:
            ser.close()
        root.quit()

# =====================
# GUI SETUP
# =====================
root = tk.Tk()
root.title("🤖 Voice Robot Arm")
root.geometry("900x750")

style = ttk.Style()
style.configure("Magnet.TButton", foreground="green", font=("Arial", 10, "bold"))

ttk.Label(ttk.LabelFrame(root, text="🔌 Status", padding=10),
          text="✅ Arduino" if SERIAL_AVAILABLE else "⚠️ Simulation").pack()
root.children[list(root.children.keys())[-1]].pack(fill="x", padx=10, pady=5)

control_frame = ttk.LabelFrame(root, text="🎮 Manual Control", padding=10)
control_frame.pack(fill="x", padx=10, pady=5)

s1 = tk.Scale(control_frame, from_=0, to=180, orient="horizontal", label="Base", command=slider_changed)
s2 = tk.Scale(control_frame, from_=0, to=180, orient="horizontal", label="Shoulder", command=slider_changed)
s3 = tk.Scale(control_frame, from_=0, to=180, orient="horizontal", label="Elbow", command=slider_changed)
s4 = tk.Scale(control_frame, from_=0, to=180, orient="horizontal", label="Wrist", command=slider_changed)
s1.set(HOME[0]); s2.set(HOME[1]); s3.set(HOME[2]); s4.set(HOME[3])
s1.pack(fill="x"); s2.pack(fill="x"); s3.pack(fill="x"); s4.pack(fill="x")

btn1 = ttk.Frame(root)
btn1.pack(fill="x", padx=10, pady=5)
ttk.Button(btn1, text="🏠 Home", command=go_home).pack(side="left", padx=5)
magnet_btn = ttk.Button(btn1, text="⭕ Magnet OFF", command=toggle_magnet)
magnet_btn.pack(side="left", padx=5)
ttk.Button(btn1, text="💾 Save Object", command=save_object_position).pack(side="left", padx=5)
ttk.Button(btn1, text="📍 Save Surface", command=save_surface_position).pack(side="left", padx=5)
ttk.Button(btn1, text="📂 Load Surface", command=load_surface_position).pack(side="left", padx=5)

btn2 = ttk.Frame(root)
btn2.pack(fill="x", padx=10, pady=5)
ttk.Button(btn2, text="📦 Objects", command=show_objects).pack(side="left", padx=5)
ttk.Button(btn2, text="🎯 Surfaces", command=show_surfaces).pack(side="left", padx=5)
ttk.Button(btn2, text="🛣️ Waypoints", command=edit_waypoints).pack(side="left", padx=5)
ttk.Button(btn2, text="🤖 Manual P&P", command=manual_pick_and_place).pack(side="left", padx=5)
ttk.Button(btn2, text="📜 History", command=show_history).pack(side="left", padx=5)
ttk.Button(btn2, text="🔄 Reset", command=reset_positions).pack(side="left", padx=5)
ttk.Button(btn2, text="🚪 Quit", command=quit_application).pack(side="left", padx=5)

voice_frame = ttk.LabelFrame(root, text="🎤 Voice", padding=10)
voice_frame.pack(fill="x", padx=10, pady=5)
record_btn = ttk.Button(voice_frame, text="🎤 Record Command (5s)", command=start_recording)
record_btn.pack()

log_frame = ttk.LabelFrame(root, text="📋 Log", padding=10)
log_frame.pack(fill="both", expand=True, padx=10, pady=5)
log_box = scrolledtext.ScrolledText(log_frame, height=18, wrap=tk.WORD, font=("Consolas", 9))
log_box.pack(fill="both", expand=True)

threading.Thread(target=command_processor_thread, daemon=True).start()

send_servos(HOME[0], HOME[1], HOME[2], HOME[3], 0)
log_text("✅ System ready\n" + "="*60)

root.mainloop()
if SERIAL_AVAILABLE and ser:
    ser.close()
