# Voice-Controlled Pick-and-Place Robotic Arm

A desktop robotic arm that picks up objects with an electromagnet and moves them between surfaces when you tell it to: *"put the bottle on the shelf."* Speech is transcribed, a small local LLM (TinyLlama-1.1B via llama.cpp) extracts **which object** and **which surface**, and the arm runs a taught pick-and-place routine with waypoints to avoid obstacles.

Major undergraduate project ("Design and Development of Robotic Arm with LLM-Assisted Commands"), B.E. Robotics & AI Engineering, Bangalore Institute of Technology, 2025–26. Team: Rishi R B, Sakshi Sunil, Sanjay K N and Sanvi S P, guided by Dr. Chandrashekar A.

**My role:** project lead. I designed and built the system end to end (mechanical design and CAD, servo sizing, Arduino firmware, the voice and LLM control software, and waypoint routing), with teammates assisting.

The CAD design in our project report has six joints and a two-finger gripper. The prototype in this repo, as built, drives four servos (base, shoulder, elbow, wrist) with an electromagnet end effector.

<!-- Add a demo video or GIF here, e.g. ![demo](media/demo.gif) -->

## How it works

```
Record 5 s of audio ──► Google Speech Recognition ──► text
        │
        ▼
TinyLlama-1.1B (llama.cpp, local CPU) ──► {"object": "...", "surface": "..."}
        │  (keyword-matching fallback if the LLM output is invalid)
        ▼
Look up object's current spot + a free spot on the target surface
        │
        ▼
Pick-and-place sequence ──► serial (COM3, 115200) ──► Arduino ──► PCA9685 ──► 4 servos + electromagnet
```

1. **Speech to text:** the GUI records a fixed 5-second clip with `sounddevice` and sends it to Google's free speech API (`SpeechRecognition`). This step needs an internet connection.
2. **Command parsing:** the transcript, plus the lists of known objects and surfaces, goes to TinyLlama with a short prompt asking for JSON. If the output isn't valid JSON with both fields, a keyword fallback looks for a known object name and surface name in the text.
3. **Planning:** objects are stored as surface references (e.g. `"bottle": "floor 3"`). The destination spot is picked at random from the free spots on the requested surface.
4. **Motion:** every pose is a set of **taught joint angles**, not inverse kinematics. Surfaces can have an approach waypoint and a lift height for obstacle avoidance:
   - HOME → rotate base to the waypoint → move shoulder/elbow/wrist to the waypoint
   - rotate base over the spot → descend → magnet ON/OFF → lift to the safe shoulder height
   - rotate back to the waypoint → move shoulder/elbow/wrist home → rotate base home
5. **State:** after each move, the object's current location and a timestamped movement history are saved to JSON.

## Hardware

- Arduino board connected over USB serial
- PCA9685 16-channel PWM servo driver (channels 0–3)
- 4 servos: base, shoulder, elbow, wrist
- Electromagnet as the end effector, switched from Arduino digital pin 8 through a driver circuit
- External power supply for the servos and electromagnet

## Software setup

```bash
pip install -r requirements.txt
```

1. Download a TinyLlama GGUF model (for example `tinyllama-1.1b-chat-v1.0.Q4_K_M.gguf` from Hugging Face) into a `models/` folder. Models are not committed to this repo.
2. Upload `arduino/arm_controller/arm_controller.ino` to the Arduino (requires the Adafruit PWM Servo Driver library).
3. Check the serial port in `voice_robot_arm.py` (default `COM3`). Without a board connected, the GUI still runs in simulation mode and logs the moves.
4. Run:

```bash
python voice_robot_arm.py
```

## Using it

1. **Teach surfaces:** move the arm with the sliders and click **Save Surface**. Each save on the same surface adds a numbered spot (`floor 1`, `floor 2`, ...).
2. **Teach waypoints:** click **Waypoints**, choose a surface, position the arm at the safe approach pose, and enter the lift shoulder angle.
3. **Register objects:** click **Save Object** and say which surface spot each object starts on.
4. **Move things:** click **Record Command** and say e.g. *"pick up the tube and put it on the shelf,"* or use **Manual P&P** to choose from dropdowns.

Other buttons: Home, magnet toggle (for testing), Load Surface, Objects, Surfaces, History, Reset (objects back to their initial spots), Quit.

### Serial protocol

```
J <base> <shoulder> <elbow> <wrist> <magnet>
e.g.  J 90 150 180 40 1
```

Angles are 0–180 degrees (clamped on the Arduino). `magnet` is 1 for on and 0 for off.

### Data files (created on first run)

| File | Contents | Kept after quit? |
|---|---|---|
| `surface_positions.json` | Taught joint angles for every spot on every surface | Yes |
| `surface_waypoints.json` | Approach waypoint and lift shoulder angle per surface | Yes |
| `objects_initial_positions.json` | Where each object starts, e.g. `"bottle": "floor 1"` | Yes |
| `objects_current_positions.json` | Where each object is now | No |
| `movement_history.json` | Timestamped log of moves | No |

## Limitations and lessons learned

- **The LLM is the weakest link.** TinyLlama-1.1B often truncated names (`"bottl"`) or ignored the command and repeated an earlier answer, so the keyword fallback handles many commands. A larger instruction-tuned model, or constrained JSON output (llama.cpp grammars) with validation against the known names, would make parsing reliable.
- **Speech recognition is online.** Google's API needs internet. An offline model such as Whisper or Vosk would make the whole pipeline local.
- **No sensing.** Positions are taught joint angles and obstacle avoidance comes from fixed waypoints. There's no camera, inverse kinematics or collision checking, so objects must be where the arm was taught they are.
- **Open-loop timing.** Each move is followed by a fixed 1-second pause rather than waiting for the arm to finish, and there are no software joint limits beyond the Arduino's 0–180 clamp.
- **Single-file prototype.** GUI, serial, parsing and planning live in one script with globals. Splitting it into modules would make it testable.

## Possible next steps

- Constrained JSON parsing plus a test set of spoken commands to measure parsing accuracy
- Smooth, speed-limited servo motion on the Arduino
- A camera with an object detector (e.g. YOLOv8) to locate objects instead of relying on taught spots
