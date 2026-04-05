import os
from flask import Flask, request, jsonify
import threading
import firebase_admin
from firebase_admin import credentials, firestore, messaging
import cloudinary
import cloudinary.uploader
import datetime
import traceback

app = Flask(__name__)

# ════════════════════════════════════════════
# CLOUDINARY SETUP
# ════════════════════════════════════════════
cloudinary.config(
    cloud_name="dtixqjrml",
    api_key="215651613889572",
    api_secret="ji-4CLRIhDjYDbKW0hr04wuyGYg",
    secure=True
)

# ════════════════════════════════════════════
# FIREBASE SETUP
# ════════════════════════════════════════════
try:
    print("--- Initializing Firebase ---")
    # Try multiple possible paths for the key
    key_paths = [
        "/etc/secrets/serviceAccountKey.json", # Render Cloud Secret Path
        "serviceAccountKey.json", 
        "app/serviceAccountKey.json"
    ]
    cred = None
    for path in key_paths:
        if os.path.exists(path):
            print(f"  🔑 Using key: {path}")
            cred = credentials.Certificate(path)
            break
    
    if not cred:
        raise FileNotFoundError("No serviceAccountKey.json found in root or app/ folder.")
        
    firebase_admin.initialize_app(cred)
    db = firestore.client()
    print("✅ Firebase initialized successfully")
except Exception as e:
    print(f"❌ CRITICAL ERROR: Firebase failed to initialize: {e}")
    db = None

# ════════════════════════════════════════════
# FULL CLASSIFICATION SYSTEM
# ════════════════════════════════════════════

WILD_ANIMALS = [
    "tiger", "elephant", "leopard", "lion", "bear",
    "zebra", "giraffe", "wolf", "deer", "fox",
    "hyena", "cheetah", "panther", "boar", "bison",
    "rhinoceros", "crocodile", "snake", "monkey",
    "raccoon", "skunk", "cobra", "king cobra", "viper",
    "mamba", "python", "black panther", "wild dog"
]

DOMESTIC_ANIMALS = [
    "cat", "dog", "horse", "sheep", "cow",
    "goat", "donkey", "chicken", "duck", "rabbit"
]

# ✅ COCO animals detected by YOLOv8
COCO_ANIMALS = [
    "bird", "cat", "dog", "horse", "sheep", "cow",
    "elephant", "bear", "zebra", "giraffe"
]

# ✅ Non-animal objects from COCO dataset
NON_ANIMAL_OBJECTS = [
    "person", "bicycle", "car", "motorcycle", "airplane",
    "bus", "train", "truck", "boat", "traffic light",
    "fire hydrant", "stop sign", "parking meter", "bench",
    "backpack", "umbrella", "handbag", "tie", "suitcase",
    "frisbee", "skis", "snowboard", "sports ball", "kite",
    "baseball bat", "baseball glove", "skateboard", "surfboard",
    "tennis racket", "bottle", "wine glass", "cup", "fork",
    "knife", "spoon", "bowl", "banana", "apple", "sandwich",
    "orange", "broccoli", "carrot", "hot dog", "pizza",
    "donut", "cake", "chair", "couch", "potted plant",
    "bed", "dining table", "toilet", "tv", "laptop",
    "mouse", "remote", "keyboard", "cell phone", "microwave",
    "oven", "toaster", "sink", "refrigerator", "book",
    "clock", "vase", "scissors", "teddy bear", "hair drier",
    "toothbrush"
]


def classify_detection(detected_name):
    """
    Classify ANY detected object into proper category.
    Returns: (category, is_animal, is_dangerous)
    """
    name = detected_name.lower().strip()

    # ── Wild Animals → dangerous ──
    if name in WILD_ANIMALS:
        return "wild", True, True

    # ── Domestic Animals → safe ──
    if name in DOMESTIC_ANIMALS:
        return "domestic", True, False

    # ── COCO Animals not in wild/domestic lists ──
    if name in COCO_ANIMALS:
        # bird, etc. — animal but not specifically wild/domestic
        return "animal", True, False

    # ── Person ──
    if name == "person":
        return "person", False, False

    # ── Vehicle ──
    if name in ["car", "truck", "bus", "motorcycle",
                 "bicycle", "airplane", "train", "boat"]:
        return "vehicle", False, False

    # ── Other objects ──
    if name in NON_ANIMAL_OBJECTS:
        return "object", False, False

    # ── Unknown — treat as unknown ──
    return "unknown", False, False


# ════════════════════════════════════════════
# FCM — SMART NOTIFICATIONS
# ════════════════════════════════════════════
def send_fcm_notifications(
    detected_name, category, is_animal, is_dangerous,
    image_url, location, latitude, longitude
):
    """
    Send FCM notifications:
    - Wild animals     → 🚨 ALARM to ALL (officers + civilians)
    - Domestic animals → 🐾 Normal to officers + civilians
    - Person           → 👤 Alert to officers only
    - Objects          → 📦 Info to officers only
    """
    officer_tokens = []
    civilian_tokens = []

    # --- Fetch Officer Tokens ---
    try:
        for doc in db.collection('officers').stream():
            data = doc.to_dict()
            token = data.get('fcmToken')
            name = data.get('Name', 'Unknown')
            if token:
                officer_tokens.append({
                    'token': token,
                    'name': name,
                    'role': 'officer'
                })
    except Exception as e:
        print(f"  ⚠️ Error fetching officer tokens: {e}")

    # --- Fetch Civilian Tokens ---
    try:
        for doc in db.collection('civilians').stream():
            data = doc.to_dict()
            token = data.get('fcmToken')
            name = data.get('displayName', 'Unknown')
            if token:
                civilian_tokens.append({
                    'token': token,
                    'name': name,
                    'role': 'civilian'
                })
    except Exception as e:
        print(f"  ⚠️ Error fetching civilian tokens: {e}")

    print(f"  📱 Officer tokens: {len(officer_tokens)}")
    print(f"  📱 Civilian tokens: {len(civilian_tokens)}")

    # --- Decide WHO gets notifications ---
    tokens_to_notify = []

    if is_dangerous:
        # 🚨 WILD ANIMAL → notify EVERYONE
        tokens_to_notify = officer_tokens + civilian_tokens
        
        # Unique High-Intensity Alerts
        if detected_name in ["snake", "cobra", "king cobra", "viper", "mamba"]:
            title = f"🐍 CRITICAL: {detected_name.upper()} SPOTTED!"
            body = f"⚠️ EMERGENCY! A venomous {detected_name} was detected at {location}! Stay still and call for help!"
            sound = "urgent_siren"
            notif_priority = "max"
        elif detected_name in ["tiger", "lion", "leopard", "black panther"]:
            title = f"🐅 CRITICAL: {detected_name.upper()} SPOTTED!"
            body = f"🚨 DANGER! A {detected_name} has been detected near {location}! All personnel must seek shelter immediately!"
            sound = "urgent_siren"
            notif_priority = "max"
        elif detected_name in ["elephant", "bison", "bear"]:
            title = f"🐘 ALERT: {detected_name.upper()} NEARBY"
            body = f"⚠️ Warning: A large {detected_name} is near {location}. Keep your distance and do not engage."
            sound = "alarm_sound"
            notif_priority = "high"
        else:
            title = "🚨 WILD ANIMAL ALERT!"
            body = (
                f"⚠️ DANGER! A {detected_name.upper()} (Wild Animal) "
                f"detected at {location}! Stay Alert!"
            )
            sound = "alarm_sound"
            notif_priority = "max"
            
        channel_id = "wild_animal_alarm"
        print(f"  🔴 {detected_name.upper()} → Notifying ALL ({len(tokens_to_notify)})")

    elif is_animal and not is_dangerous:
        # 🐾 DOMESTIC/SAFE ANIMAL → notify officers + civilians
        tokens_to_notify = officer_tokens + civilian_tokens
        title = "🐾 Animal Detected"
        body = (
            f"A {detected_name} ({category} animal) spotted at {location}."
        )
        channel_id = "general_detection"
        sound = "default"
        notif_priority = "default"
        print(f"  🟡 ANIMAL → Notifying ALL ({len(tokens_to_notify)})")

    elif category == "person":
        # 👤 PERSON → notify officers only
        tokens_to_notify = officer_tokens
        title = "👤 Person (Intrusion) Detected"
        body = f"A person (security alert) detected at {location}."
        channel_id = "general_detection"
        sound = "default"
        notif_priority = "default"
        print(f"  🔵 PERSON → Officers only ({len(tokens_to_notify)})")

    else:
        # 📦 OBJECT/VEHICLE → notify officers only
        tokens_to_notify = officer_tokens
        title = f"📦 Alert: {detected_name.title()} Spotted"
        body = f"{detected_name.title()} detected at {location}."
        channel_id = "general_detection"
        sound = "default"
        notif_priority = "low"
        print(f"  ⚪ OBJECT/VEHICLE → Officers only ({len(tokens_to_notify)})")

    if not tokens_to_notify:
        print("  ⚠️ No FCM tokens to send!")
        return "No tokens"

    # --- Build messages ---
    messages = []
    for t in tokens_to_notify:
        msg = messaging.Message(
            notification=messaging.Notification(
                title=title,
                body=body,
            ),
            data={
                'detected_name': detected_name,
                'category': category,
                'is_animal': str(is_animal).lower(),
                'is_dangerous': str(is_dangerous).lower(),
                'image_url': image_url or '',
                'location': location,
                'latitude': str(latitude),
                'longitude': str(longitude),
                'click_action': 'FLUTTER_NOTIFICATION_CLICK',
            },
            android=messaging.AndroidConfig(
                priority='high',
                notification=messaging.AndroidNotification(
                    channel_id=channel_id,
                    sound=sound,
                    priority=notif_priority,
                    default_vibrate_timings=True,
                    default_light_settings=True,
                ),
            ),
            token=t['token'],
        )
        messages.append(msg)

    # --- Send ---
    try:
        if not messages:
            print("  ⚠️ No messages to send!")
            return "No tokens"
            
        print(f"  🚀 Sending FCM to {len(messages)} devices...")
        response = messaging.send_each(messages)
        print(
            f"  ✅ FCM: {response.success_count} sent, "
            f"{response.failure_count} failed"
        )
        return f"Sent: {response.success_count}/{len(tokens_to_notify)}"
    except Exception as e:
        print(f"  ❌ FCM Error: {e}")
        return f"Error: {e}"


# ════════════════════════════════════════════
# DETECTION ENDPOINT — ACCEPTS EVERYTHING
# ════════════════════════════════════════════
@app.route('/detect', methods=['POST'])
def handle_detection():
    print("\n" + "=" * 60)
    print(f"🔔 NEW DETECTION — {datetime.datetime.now()}")
    print("=" * 60)

    try:
        detected_name = request.form.get(
            'animal_type', 'unknown'
        ).lower().strip()
        confidence = request.form.get('confidence', 0)
        location = request.form.get('location', 'Zone A')
        latitude = float(request.form.get('latitude', 0.0))
        longitude = float(request.form.get('longitude', 0.0))
        image_file = request.files.get('image')

        # ✅ Classify the detection (animal, person, object, etc.)
        category, is_animal, is_dangerous = classify_detection(
            detected_name
        )

        print(f"  Detected   : {detected_name}")
        print(f"  Category   : {category}")
        print(f"  Is Animal  : {'✅ YES' if is_animal else '❌ NO'}")
        print(f"  Dangerous  : {'🔴 YES' if is_dangerous else '🟢 NO'}")
        print(f"  Confidence : {confidence}")
        print(f"  Location   : {location}")
        print(f"  Latitude   : {latitude}")
        print(f"  Longitude  : {longitude}")

        if not image_file:
            return jsonify({"error": "No image provided"}), 400

        # --- Cloudinary upload ---
        print("  ☁️  Uploading to Cloudinary...")
        upload_result = cloudinary.uploader.upload(
            image_file,
            folder="animal_detections",
            public_id=(
                f"detect_{datetime.datetime.now().timestamp()}"
            )
        )
        cloudinary_url = upload_result.get('secure_url')
        print(f"  ✅ URL: {cloudinary_url}")

        # --- Firestore save (ALL detections) ---
        print("  🔥 Saving to Firestore...")
        if not db:
            print("  ❌ ERROR: Firestore (db) is not initialized!")
            doc_ref_id = "error_no_db"
        else:
            doc_ref = db.collection('detections').document()
            doc_data = {
                "animalType": detected_name,
                "animalCategory": category if is_animal else "",
                "detectionCategory": category,
                "isAnimal": is_animal,
                "confidence": float(confidence),
                "imageUrl": cloudinary_url,
                "timestamp": datetime.datetime.now(),
                "isDangerous": is_dangerous,
                "location": location,
                "latitude": latitude,
                "longitude": longitude,
            }
            doc_ref.set(doc_data)
            doc_ref_id = doc_ref.id
            print(f"  ✅ Doc ID: {doc_ref_id}")

        # --- FCM notifications (SMART background routing) ---
        print("  📲 Queuing FCM in background...")
        threading.Thread(target=send_fcm_notifications, kwargs={
            'detected_name': detected_name,
            'category': category,
            'is_animal': is_animal,
            'is_dangerous': is_dangerous,
            'image_url': cloudinary_url,
            'location': location,
            'latitude': latitude,
            'longitude': longitude,
        }, daemon=True).start()
        
        print("✅ Detection processed (Response sent; FCM running in background)")
        print("=" * 60 + "\n")

        return jsonify({
            "status": "success",
            "detected": detected_name,
            "category": category,
            "is_animal": is_animal,
            "is_dangerous": is_dangerous,
            "url": cloudinary_url,
            "firestore_id": doc_ref_id,
            "fcm_result": "Queued in background",
            "latitude": latitude,
            "longitude": longitude,
        }), 200

    except Exception as e:
        print(f"  ❌ ERROR: {e}")
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


if __name__ == '__main__':
    print("\n" + "=" * 60)
    print(" 🌲 FOREST GUARD SERVER")
    print(" 📡 http://0.0.0.0:5000")
    print(" 📦 Accepts ALL detections (animals + objects + people)")
    print("=" * 60 + "\n")
    app.run(host='0.0.0.0', port=5000, debug=True)