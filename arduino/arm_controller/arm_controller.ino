#include <Wire.h>
#include <Adafruit_PWMServoDriver.h>

Adafruit_PWMServoDriver pwm = Adafruit_PWMServoDriver();

#define servoMIN 150
#define servoMAX 600

#define S_BASE     0
#define S_SHOULDER 1
#define S_ELBOW    2
#define S_WRIST    3

#define MAGNET_PIN 8  // Electromagnet control pin (Arduino digital pin, not the PCA9685)

int angleToPulse(float angle) {
  angle = constrain(angle, 0, 180);
  return servoMIN + (angle / 180.0) * (servoMAX - servoMIN);
}

void setHome() {
  pwm.setPWM(S_BASE,     0, angleToPulse(90));
  pwm.setPWM(S_SHOULDER, 0, angleToPulse(150));
  pwm.setPWM(S_ELBOW,    0, angleToPulse(0));
  pwm.setPWM(S_WRIST,    0, angleToPulse(40));
}

void setup() {
  Serial.begin(115200);

  pinMode(MAGNET_PIN, OUTPUT);
  digitalWrite(MAGNET_PIN, LOW);  // Start with magnet OFF

  pwm.begin();
  pwm.setPWMFreq(60);
  delay(10);
  setHome();
  Serial.println("READY");
}

void loop() {
  if (Serial.available()) {
    char cmd = Serial.read();
    if (cmd == 'J') {
      // Command format: J <base> <shoulder> <elbow> <wrist> <magnet 0/1>
      float a1 = Serial.parseFloat();
      float a2 = Serial.parseFloat();
      float a3 = Serial.parseFloat();
      float a4 = Serial.parseFloat();
      float magnet = Serial.parseFloat();

      pwm.setPWM(S_BASE,     0, angleToPulse(a1));
      pwm.setPWM(S_SHOULDER, 0, angleToPulse(a2));
      pwm.setPWM(S_ELBOW,    0, angleToPulse(a3));
      pwm.setPWM(S_WRIST,    0, angleToPulse(a4));

      // Control electromagnet (any value above 0.5 = ON)
      if (magnet > 0.5) {
        digitalWrite(MAGNET_PIN, HIGH);
        Serial.println("OK MAGNET_ON");
      } else {
        digitalWrite(MAGNET_PIN, LOW);
        Serial.println("OK MAGNET_OFF");
      }

      Serial.print(a1); Serial.print(" ");
      Serial.print(a2); Serial.print(" ");
      Serial.print(a3); Serial.print(" ");
      Serial.print(a4); Serial.print(" ");
      Serial.println(magnet);
    }
    while (Serial.available()) Serial.read();
  }
}
