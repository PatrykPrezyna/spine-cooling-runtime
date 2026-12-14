# Power hat GPIO

Rows run from the top of the photo to the bottom, and each row is left to right. 
The assignment matches `config.yaml`. This page does not change the pinout.

![Power hat screw terminals](power-hat.jpg)

<table align="center" border="1"
       style="border-collapse: collapse; border: 1px solid black; text-align: center;">

<tr bgcolor="#e6e6e6" align="center">
  <th rowspan="2" align="center" valign="middle">Top</th>
  <th>3V3</th><th>GND</th><th>IO17</th><th>IO18</th><th>MOSI</th><th>MISO</th><th>SCLK</th><th>CE0</th><th>CE1</th><th>GND</th>
</tr>
<tr bgcolor="#e6e6e6" align="center">
  <td>3.3 V</td><td>GND</td><td>(DI)<br>Level Critical</td><td>(DI)<br>Leak Sensor</td><td>unused</td><td>unused</td><td>unused</td><td>unused</td><td>unused</td><td>GND</td>
</tr>

<tr bgcolor="#ffffff" align="center">
  <th rowspan="2" align="center" valign="middle">Second</th>
  <th>3V3</th><th>GND</th><th>TXD</th><th>RXD</th><th>IO24</th><th>IO25</th><th>IO5</th><th>IO6</th><th>IO16</th><th>GND</th>
</tr>
<tr bgcolor="#ffffff" align="center">
  <td>3.3 V</td><td>GND</td><td>unused</td><td>unused</td><td>(Pump)<br>ENA</td><td>(Pump)<br>DIR</td><td>(Pump)<br>PUL</td><td>(DO)<br>Acoustic Signal</td><td>(DI)<br>Cartridge In Place</td><td>GND</td>
</tr>

<tr bgcolor="#e6e6e6" align="center">
  <th rowspan="2" align="center" valign="middle">Third</th>
  <th>5V</th><th>GND</th><th>IO23</th><th>IO22</th><th>IDSD</th><th>IDSC</th><th>IO12</th><th>IO20</th><th>IO19</th><th>GND</th>
</tr>
<tr bgcolor="#e6e6e6" align="center">
  <td>5 V</td><td>GND</td><td>(I2C)<br>SCL<br>i2c-3</td><td>(I2C)<br>SDA<br>i2c-3</td><td>unused</td><td>unused</td><td>(DI)<br>Pump Closed</td><td>(DI)<br>Level Low</td><td>(DO)<br>Compressor</td><td>GND</td>
</tr>

<tr bgcolor="#ffffff" align="center">
  <th rowspan="2" align="center" valign="middle">Bottom</th>
  <th>5V</th><th>GND</th><th>SDA</th><th>SCL</th><th>IO4</th><th>IO27</th><th>IO21</th><th>IO13</th><th>IO26</th><th>GND</th>
</tr>
<tr bgcolor="#ffffff" align="center">
  <td>5 V</td><td>GND</td><td>(I2C)<br>SDA<br>i2c-1</td><td>(I2C)<br>SCL<br>i2c-1</td><td>(DO)<br>UPS Shutdown</td><td>(DI)<br>Ready</td><td>(DI)<br>Battery Mode</td><td>(DI)<br>Alarm</td><td>(DI)<br>DC OK</td><td>GND</td>
</tr>

</table>

Sensors on each address. Every chip is an ADS1115. The I2C address is set by the ADDR pin: GND is 0x48, V+ (VDD) is 0x49, SDA is 0x4A, and SCL is 0x4B.

| Bus | Address | ADDR pin | Sensors |
|-----|---------|----------|---------|
| i2c-1 | 0x48 | GND | Animal 1, Animal 2, Animal 3, Animal 4 |
| i2c-1 | 0x49 | V+ | Reserve 1, Reserve 2, Reserve 3, Reserve 4 |
| i2c-1 | 0x4A | SDA | Pump In, Pump Out |
| i2c-1 | 0x4B | SCL | Catheter In pressure, Catheter Out pressure |
| i2c-3 | 0x48 | GND | P0–P1 Animal Pressure 1, P2–P3 Animal Pressure 2 |
| i2c-3 | 0x49 | V+ | AIN0 flow, AIN1 unused, AIN2 unused, AIN3 unused |
| i2c-3 | 0x4A | SDA | Cartrige In, Coolplate 1, Coolplate 2, Room Temp |
| i2c-3 | 0x4B | SCL | Tip, Cartrige Out, Catheter In, Catheter Out |

Levels used by the runtime:

- Compressor on IO19 is active-high. High turns the compressor on.
- Pump ENA on IO24 is active-low. Low energizes the motor.
- Leak Sensor, Level Low, Level Critical, and Cartridge In Place use a pull-up. An open switch reads on. Short the switch wire to ground for off.
- Pump Closed on IO12 uses a pull-up and is active-low. Short IO12 to ground when the head is latched. An open switch reads off.
- UPS inputs (DC OK, Alarm, Battery Mode, Ready) are active-low with a pull-down. A low pin reads on.
- UPS shutdown on IO4 is an output. Low commands the UPS to shut down. Idle is high.
