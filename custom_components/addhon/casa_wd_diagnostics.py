# SPDX-License-Identifier: AGPL-3.0-or-later
"""Casa native diagnostic sensors for one validated Haier WD model.

Local extension of addhOn 5.32.0. Reads the existing coordinator snapshot only.
Never sends a command, modifies the engine, calls the API or serializes a dump.
Catalogue schema fields are not actual readings: only a shadow value proved to
have been received (and still equal to what the cloud delivered) is shown.

The raw-source gate uses exact HonAttribute provenance from the installed
version's client/engine/attributes.py. Fail closed if its contract changes.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
import math
import re

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory

from .base_entity import HonBaseEntity
from .client.engine.attributes import HonAttribute
from .const import APPLIANCE_WD

MODEL = "HWD100BD1499U1NI"

# Exact audited catalogue keys that have no dedicated existing control. 19
# undocumented i-Refresh internals, 7 candidates/dependencies, 4 metadata/stats.
# This is an audit inventory, not a settable schema, and none is writable here.
CATALOGUE_FIELDS = (
    "airWashPara2", "airWashPara3", "airWashPara4", "airWashPara5",
    "airWashPara6", "airWashPara7", "airWashPara9", "airWashPara10",
    "airWashPara11", "airWashPara12", "airWashPara13", "airWashPara15",
    "airWashPara16", "airWashPara19", "airWashPara21", "airWashPara24",
    "airWashPara27", "airWashPara31", "airWashPara36",
    "autoDetergentStatus", "autoSoftenerStatus",
    "delayStatus", "dryOption", "dryProgFlag", "dryTime", "dryTimeMM",
    "energyLabel", "programCluster", "programFamily", "remainingTime",
)

# All 51 unmapped shadow fields from the sanitized audit. These are not 51
# independent commands. Four concerning raw text/payload/duplicate error data
# are permanently withheld from state attributes. Only numeric scalar values
# with verified shadow provenance may be reported by the technical inventory.
TECHNICAL_FIELDS = (
    "airWashTempLevel", "airWashTime", "antiAllergyStatus",
    "autoDetergentStatus", "autoDisinfectantStatus", "autoSoftenerStatus",
    "buzzerDisabled", "buzzerDisabledCurrent", "clothesAnionStatus",
    "commandHistory", "creaseResistSoakStatus", "defSetAllowed",
    "delayStatus", "detWarn", "detergentBStatus", "detergentType",
    "dryProgFlag", "dryStatus", "dryTime", "errorCode", "errorDescription",
    "highWaterLevelStatus", "intelligenceStatus", "laundryCycleStatus",
    "loosenStatus", "message", "prCode", "purifiedWashStatus",
    "remainingMainWashTime", "remainingStandbyTime", "shoesAnionStatus",
    "soakWashStatus", "socksAnionStatus", "softWarn", "speedUpStatus",
    "standbyTimeExtended", "strongStatus", "temp0to30", "temp40",
    "temp60to90", "texture", "toyAnionStatus", "uvSterilizationStatus",
    "voiceModuleDataDef", "voiceModuleOnOffStatus", "voiceModuleVolume",
    "voiceModuleWakeStatus", "voiceModuleWakeUp", "voiceStatus",
    "washSpeed", "washerDryIntensity",
)
WITHHELD_TECHNICAL = frozenset(
    {"commandHistory", "errorDescription", "message", "errorCode"}
)

# Key, name (all explicitly raw), icon, enabled by default.
# Native Italian names deliberately avoid requiring a translation-file change.
# Separate from the user's staged option controls; no binary/device-class
# semantics or units are assigned to codes whose meanings remain unverified.
# Every one of the 30 unmatched settable catalogue IDs receives its own raw
# sensor. The additional technical/absent catalogue IDs are disabled by
# default and still registered for manual read-only enablement.
RAW_FIELDS = (
    ("autoDetergentStatus", "Autodosaggio detersivo", "mdi:cup-water", True),
    ("autoSoftenerStatus", "Autodosaggio ammorbidente", "mdi:cup-water", True),
    ("detWarn", "Segnale detersivo", "mdi:alert-circle-outline", True),
    ("softWarn", "Segnale ammorbidente", "mdi:alert-circle-outline", True),
    ("detergentType", "Tipo detersivo", "mdi:cup-water", True),
    ("buzzerDisabled", "Suoneria impostata", "mdi:volume-off", True),
    ("buzzerDisabledCurrent", "Suoneria corrente", "mdi:volume-off", True),
    ("dryStatus", "Stato asciugatura", "mdi:tumble-dryer", True),
    ("dryTime", "Tempo asciugatura", "mdi:timer-outline", True),
    ("remainingMainWashTime", "Tempo residuo lavaggio principale", "mdi:timer-outline", True),
    ("delayStatus", "Flag ritardo", "mdi:clock-outline", True),
    ("dryProgFlag", "Flag programma asciugatura", "mdi:tumble-dryer", True),
    ("remainingStandbyTime", "Tempo residuo standby", "mdi:timer-outline", False),
    ("standbyTimeExtended", "Indicatore estensione standby", "mdi:timer-outline", False),
    ("airWashTempLevel", "Livello temperatura i-Refresh", "mdi:thermometer", False),
    ("airWashTime", "Tempo i-Refresh", "mdi:timer-outline", False),
    ("washSpeed", "Codice velocità lavaggio", "mdi:rotate-3d-variant", False),
    ("washerDryIntensity", "Intensità lavaggio/asciugatura", "mdi:tune-variant", False),
    ("temp0to30", "Contatore temperatura 0–30 (shadow)", "mdi:thermometer-low", False),
    ("temp40", "Contatore temperatura 40 (shadow)", "mdi:thermometer", False),
    ("temp60to90", "Contatore temperatura 60–90 (shadow)", "mdi:thermometer-high", False),
    # Additional catalogue-only keys (no duplicate rows for the five overlaps).
    *((field, f"i-Refresh {field}", "mdi:code-tags", False)
      for field in CATALOGUE_FIELDS if field.startswith("airWashPara")),
    ("dryOption", "Codice opzione asciugatura", "mdi:tumble-dryer", False),
    ("dryTimeMM", "Campo asciugatura dryTimeMM", "mdi:timer-outline", False),
    ("energyLabel", "Metadato energyLabel", "mdi:tag-outline", False),
    ("programCluster", "Metadato programCluster", "mdi:code-tags", False),
    ("programFamily", "Metadato programFamily", "mdi:code-tags", False),
    ("remainingTime", "Campo catalogo remainingTime", "mdi:timer-outline", False),
)

# Scalar-only constraint: arbitrary strings, dicts, IDs, logs and other blobs
# are never returned. Preserve legitimate numeric codes (including zero). For
# statistics percentages, numeric-string values are parsed separately.
_NUMERIC = re.compile(r"[+-]?[0-9]+(?:\.[0-9]+)?\Z")
_PROGRAM_NAME = re.compile(r"(?:HQD_|IOT_|PROGRAMS\.)[A-Z0-9_.]{1,120}\Z")
_MAX_ABS = 2 ** 53 - 1
_MAX_PROGRAM_ROWS = 30
_MAX_LOAD_ROWS = 100


def _mapping(value):
    return value if isinstance(value, Mapping) else {}


def supports_model(data) -> bool:
    data = _mapping(data)
    return data.get("type") == APPLIANCE_WD and data.get("model") == MODEL


def _safe_raw(value):
    # bool is intentionally excluded: preserve only numeric values of these
    # audited fields; no implicit True == 1 conversion.
    if type(value) in (int, float):
        return value if abs(value) <= _MAX_ABS and math.isfinite(value) else None
    if isinstance(value, str) and len(value) <= 32 and _NUMERIC.fullmatch(value):
        try:
            number = float(value)
        except (ValueError, OverflowError):
            return None
        return value if math.isfinite(number) and abs(number) <= _MAX_ABS else None
    return None


def _number(value):
    value = _safe_raw(value)
    if value is None:
        return None
    if type(value) in (int, float):
        return value
    try:
        # Keep whole counts as integers where possible; preserve numeric format
        # only for raw shadow sensors, not for explicit statistics counts.
        return int(value)
    except ValueError:
        return float(value)


def _nonnegative(value):
    value = _number(value)
    return value if value is not None and value >= 0 else None


def _percentage(value):
    value = _number(value)
    return value if value is not None and 0 <= value <= 100 else None


def _timestamp(value):
    if isinstance(value, str) and len(value) <= 40:
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value if value.utcoffset() is not None else None
    return None


def _confirmed_shadow(value):
    """Return (numeric value, received_at ISO, source) or (None, None, None).

    HonAttribute's public received_at/received_via refer to the last cloud
    delivery, not necessarily the locally held value after a shield/write.
    Check _received_value against _value on the verified installed 5.32.0
    implementation (read only); neither is a public remote API. Refuse all
    values if the fields do not exist. Recheck around the read in case the
    engine has pushed an update while the coordinator is being rendered.
    """
    if not isinstance(value, HonAttribute):
        return None, None, None
    try:
        delivered = value._received_value
        at = _timestamp(value.received_at)
        via = value.received_via
        if (
            delivered is None
            or value._value != delivered
            or value.lock
            or at is None
            or via not in ("rest", "mqtt")
        ):
            return None, None, None
        observed = _safe_raw(value.value)
        if (
            observed is None
            or value._received_value != delivered
            or value._value != delivered
            or value.lock
            or value.received_at != at
            or value.received_via != via
        ):
            return None, None, None
        return observed, at.isoformat(), via
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None, None, None


def observed_attribute(data, key):
    """Exact shadow provenance only; never `_get_attr` or catalogue defaults."""
    if not supports_model(data) or key in WITHHELD_TECHNICAL:
        return None, None, None
    # The coordinator's _get_attributes merges statistics and settings too.
    # An existing nested shadow parameter must not be overridden by one of
    # those sources; if present but invalid, do not fall through. The
    # flattened form is accepted only with HonAttribute cloud provenance.
    attributes = _mapping(data.get("attributes"))
    shadow = _mapping(attributes.get("parameters"))
    if key in shadow:
        return _confirmed_shadow(shadow[key])
    # In the degraded flattened-only coordinator shape, the final key may
    # have come from statistics/settings. If either source contains it, the
    # value's provenance is ambiguous; even a HonAttribute must not override
    # this rule. This is intentionally conservative about missing readings.
    if key in _mapping(data.get("statistics")) or key in _mapping(data.get("settings")):
        return None, None, None
    return _confirmed_shadow(attributes.get(key))


def _statistics(data):
    # hon_client builds this *separate* snapshot from appliance.statistics,
    # refreshed by its existing cadence (up to 10 minutes and at cycle end).
    return _mapping(_mapping(data).get("statistics")) if supports_model(data) else {}


def _nested(data, *parts):
    for part in parts:
        data = _mapping(data).get(part)
    return data


def _programme_rows(statistics):
    payload = statistics.get("mostUsedPrograms")
    if not isinstance(payload, list):
        return None
    result = []
    for row in payload[:_MAX_PROGRAM_ROWS]:
        row = _mapping(row)
        name = row.get("programName")
        count = _nonnegative(row.get("count"))
        # Accept only recognized catalogue-name namespaces, never arbitrary labels
        # or full payloads. Keep duplicate rows separate.
        if not isinstance(name, str) or not _PROGRAM_NAME.fullmatch(name) or count is None:
            continue
        result.append({"programName": name, "count": count})
    return result


def _load_counts(statistics):
    payload = statistics.get("loadingPercentage")
    if not isinstance(payload, list):
        return None
    valid = positive_max = 0
    for row in payload[:_MAX_LOAD_ROWS]:
        row = _mapping(row)
        current, maximum = _nonnegative(row.get("current")), _nonnegative(row.get("max"))
        if current is None or maximum is None:
            continue
        valid += 1
        positive_max += 1 if maximum > 0 else 0
    return valid, positive_max


class _HonCasaWdDiagnostic(HonBaseEntity, SensorEntity):
    """Stable model-local unique_id, same HA device and coordinator as addhOn."""
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator, appliance_id, key, name, icon, enabled=True):
        super().__init__(coordinator, appliance_id)
        self.casa_key = key
        self._attr_unique_id = f"{appliance_id}_casa_wd_{key}"
        self._attr_name = name
        self._attr_icon = icon
        self._attr_entity_registry_enabled_default = enabled

    @property
    def available(self):
        return supports_model(self._appliance_data) and super().available


class HonCasaWdRawSensor(_HonCasaWdDiagnostic):
    def __init__(self, coordinator, appliance_id, field, name, icon, enabled):
        super().__init__(
            coordinator, appliance_id, f"raw_{field}", f"{name} (dato grezzo)", icon, enabled
        )
        self.field = field

    @property
    def native_value(self):
        if not self.available:
            return None
        return observed_attribute(self._appliance_data, self.field)[0]

    @property
    def extra_state_attributes(self):
        if not self.available:
            return {}
        value, at, via = observed_attribute(self._appliance_data, self.field)
        # Exposed source explicitly denotes a last observed value, not a fresh
        # polling timestamp. Unchanged cloud values do not move received_at.
        return {
            "field": self.field,
            "source": "hOn shadow (ultima ricezione confermata)",
            "received_at": at,
            "received_via": via,
        } if value is not None else {"field": self.field}


class HonCasaWdTechnicalSensor(_HonCasaWdDiagnostic):
    """Optional grouped low-level shadow fields; no raw payload or error duplicates."""
    def __init__(self, coordinator, appliance_id):
        super().__init__(
            coordinator, appliance_id, "technical_inventory",
            "Inventario telemetria tecnica (diagnostica)", "mdi:code-braces", False
        )

    def _values(self):
        if not self.available:
            return {}
        return {
            key: observed_attribute(self._appliance_data, key)[0]
            for key in TECHNICAL_FIELDS if key not in WITHHELD_TECHNICAL
        }

    @property
    def native_value(self):
        values = self._values()
        return sum(value is not None for value in values.values()) if values else None

    @property
    def extra_state_attributes(self):
        values = self._values()
        if not values:
            return {}
        return {
            "source": "hOn shadow (ultima ricezione confermata)",
            "audited_field_count": len(TECHNICAL_FIELDS),
            "observed_values": values,
            "withheld_fields": sorted(WITHHELD_TECHNICAL),
        }


# Native statistics sensors: fields known from the actual WD diagnostic source.
# Maintenance state is raw count + four raw API fields, not time-to-clean or %
# physical; no long-term state_class claimed. Three percentages explicitly
# validate 0..100. No arbitrary logs or complete payloads.
_STAT_ROWS = (
    ("programsCounter", "Contatore statistiche hOn", "mdi:counter", True),
    ("temp0to30", "Distribuzione lavaggi 0–30 °C", "mdi:thermometer-low", True),
    ("temp40", "Distribuzione lavaggi 40 °C", "mdi:thermometer", True),
    ("temp60to90", "Distribuzione lavaggi 60–90 °C", "mdi:thermometer-high", True),
    ("filterCleaning", "Statistiche pulizia filtro (grezzo)", "mdi:filter", False),
    ("drumCleaning", "Statistiche pulizia cestello (grezzo)", "mdi:washing-machine", False),
    ("drawerCleaning", "Statistiche pulizia cassetto (grezzo)", "mdi:drawer", True),
    ("lastCheckup", "Ultimo check-up hOn", "mdi:calendar-check", True),
    ("mostUsedPrograms", "Programmi più utilizzati (campione hOn)", "mdi:format-list-numbered", True),
    ("loadingPercentage", "Rilevazioni carico (campione hOn)", "mdi:weight", True),
    ("resultCode", "Codice risposta statistiche (grezzo)", "mdi:code-tags", False),
)
_TEMP_KEYS = frozenset({"temp0to30", "temp40", "temp60to90"})
_MAINTENANCE_KEYS = frozenset({"filterCleaning", "drumCleaning", "drawerCleaning"})


class HonCasaWdStatisticSensor(_HonCasaWdDiagnostic):
    def __init__(self, coordinator, appliance_id, field, name, icon, enabled):
        super().__init__(coordinator, appliance_id, f"stat_{field}", name, icon, enabled)
        self.field = field
        if field in _TEMP_KEYS:
            self._attr_native_unit_of_measurement = "%"
        elif field == "lastCheckup":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP

    def _raw_maintenance(self, statistics):
        section = _mapping(statistics.get(self.field))
        return {key: _number(section.get(key)) for key in ("tot", "count", "remaining", "percentage")}

    @property
    def native_value(self):
        if not self.available:
            return None
        statistics = _statistics(self._appliance_data)
        if self.field == "programsCounter":
            return _nonnegative(statistics.get(self.field))
        if self.field in _TEMP_KEYS:
            return _percentage(_nested(statistics, "temperatureUsage", "tempUsageStatistics", self.field))
        if self.field in _MAINTENANCE_KEYS:
            return self._raw_maintenance(statistics)["count"]
        if self.field == "lastCheckup":
            return _timestamp(statistics.get(self.field))
        if self.field == "mostUsedPrograms":
            rows = _programme_rows(statistics)
            return len(rows) if rows is not None else None
        if self.field == "loadingPercentage":
            counts = _load_counts(statistics)
            return counts[0] if counts is not None else None
        if self.field == "resultCode":
            return _safe_raw(statistics.get(self.field))
        return None

    @property
    def extra_state_attributes(self):
        if not self.available:
            return {}
        statistics = _statistics(self._appliance_data)
        extra = {"source": "hOn statistics (cache dell'integrazione)", "field": self.field}
        if self.field in _MAINTENANCE_KEYS:
            extra.update(self._raw_maintenance(statistics))
            extra["interpretation"] = "Contatori grezzi, non soglia o scadenza verificata"
        elif self.field == "mostUsedPrograms":
            extra["rows"] = _programme_rows(statistics)
            extra["interpretation"] = "Campione restituito, periodo non dichiarato"
        elif self.field == "loadingPercentage":
            counts = _load_counts(statistics)
            extra["records_with_positive_max"] = counts[1] if counts is not None else None
            extra["interpretation"] = "Numero rilevazioni, non percentuale di riempimento"
        return extra


def create_casa_wd_sensors(coordinator, appliance_id, data):
    """Called from addhOn's existing sensor platform; never creates on other models."""
    if not supports_model(data):
        return []
    return [
        *(HonCasaWdRawSensor(coordinator, appliance_id, *row) for row in RAW_FIELDS),
        HonCasaWdTechnicalSensor(coordinator, appliance_id),
        *(HonCasaWdStatisticSensor(coordinator, appliance_id, *row) for row in _STAT_ROWS),
    ]
