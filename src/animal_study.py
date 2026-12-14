"""Animal-study page only. Not part of the clinical device.

Nasal temperature reads the Reserve 1 probe until that sensor is renamed.
Animal Pressure 1 and Animal Pressure 2 are the two pairs on the spare
ADS1115 (I2C bus 3, 0x48).
"""

from __future__ import annotations

NASAL_DISPLAY = "Nasal"
NASAL_SOURCE_LABEL = "Reserve 1"
ANIMAL_PRESSURE_1 = "Animal Pressure 1"
ANIMAL_PRESSURE_2 = "Animal Pressure 2"

# Guided checklist the anesthesiologist acknowledges during a study.
ANIMAL_STUDY_STEPS = (
    "Confirm a fluoroscopy image was taken before the experiment starts",
    "Place the CSF transducer at the right height and take a picture to confirm",
    "Take a fluoroscopy image at the end of the procedure",
)


def animal_study_temperature_sources(
    names: list[str],
    catheter_in_label: str = "Catheter In",
) -> list[tuple[str, str]]:
    """Return ``(display name, source label)`` for the animal temperature tab.

    Order is Tip, catheter input, the four animal probes, then Nasal.
    Nasal reads Reserve 1 until that probe has its own name.
    """
    ordered = [str(name) for name in names]
    by_key = {" ".join(name.lower().split()): name for name in ordered}

    def pick(*keys: str, fallback: str) -> str:
        for key in keys:
            found = by_key.get(key)
            if found:
                return found
        return fallback

    tip = pick("tip", fallback="Tip")
    catheter = pick(catheter_in_label.lower(), "catheter in", fallback=catheter_in_label)
    animals = [name for name in ordered if name.lower().startswith("animal")]
    while len(animals) < 4:
        animals.append(f"Animal {len(animals) + 1}")
    nasal_source = pick("reserve 1", fallback=NASAL_SOURCE_LABEL)

    rows = [(tip, tip), (catheter, catheter)]
    rows.extend((name, name) for name in animals[:4])
    rows.append((NASAL_DISPLAY, nasal_source))
    return rows
