# Thermistor PCB map

PCB labels TH1–TH16 follow the UI order. On each ADS1115, AIN0 is the first pin of that group of four. TH1–TH8 are on GPIO 22 (SDA) and GPIO 23 (SCL), which is `/dev/i2c-3` on a Raspberry Pi 5.

| PCB | UI name | Bus | Address | Pin |
|-----|---------|-----|---------|-----|
| TH1 | Tip | i2c-3 | 0x4B | AIN0 |
| TH2 | Cartrige Out | i2c-3 | 0x4B | AIN1 |
| TH3 | Catheter In | i2c-3 | 0x4B | AIN2 |
| TH4 | Catheter Out | i2c-3 | 0x4B | AIN3 |
| TH5 | Cartrige In | i2c-3 | 0x4A | AIN0 |
| TH6 | Coolplate 1 | i2c-3 | 0x4A | AIN1 |
| TH7 | Coolplate 2 | i2c-3 | 0x4A | AIN2 |
| TH8 | Room Temp | i2c-3 | 0x4A | AIN3 |
| TH9 | Animal 1 | i2c-1 | 0x48 | AIN0 |
| TH10 | Animal 2 | i2c-1 | 0x48 | AIN1 |
| TH11 | Animal 3 | i2c-1 | 0x48 | AIN2 |
| TH12 | Animal 4 | i2c-1 | 0x48 | AIN3 |
| TH13 | Reserve 1 | i2c-1 | 0x49 | AIN0 |
| TH14 | Reserve 2 | i2c-1 | 0x49 | AIN1 |
| TH15 | Reserve 3 | i2c-1 | 0x49 | AIN2 |
| TH16 | Reserve 4 | i2c-1 | 0x49 | AIN3 |
