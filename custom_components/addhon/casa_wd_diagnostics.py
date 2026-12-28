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
from datetime import datetime, timezone
import math
import re

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory

from .casa_wd_locale import casa_wd_text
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
# Legacy presentation strings retain their localized values in the resource.
# Separate from the user's staged option controls; no binary/device-class
# semantics or units are assigned to codes whose meanings remain unverified.
# Every one of the 30 unmatched settable catalogue IDs receives its own raw
# sensor. The additional technical/absent catalogue IDs are disabled by
# default and still registered for manual read-only enablement.
RAW_FIELDS = (
    ("autoDetergentStatus", casa_wd_text("raw_name.autoDetergentStatus", "Detergent auto-dose"), "mdi:cup-water", True),
    ("autoSoftenerStatus", casa_wd_text("raw_name.autoSoftenerStatus", "Softener auto-dose"), "mdi:cup-water", True),
    ("detWarn", casa_wd_text("raw_name.detWarn", "Detergent signal"), "mdi:alert-circle-outline", True),
    ("softWarn", casa_wd_text("raw_name.softWarn", "Softener signal"), "mdi:alert-circle-outline", True),
    ("detergentType", casa_wd_text("raw_name.detergentType", "Detergent type"), "mdi:cup-water", True),
    ("buzzerDisabled", casa_wd_text("raw_name.buzzerDisabled", "Buzzer setting"), "mdi:volume-off", True),
    ("buzzerDisabledCurrent", casa_wd_text("raw_name.buzzerDisabledCurrent", "Current buzzer setting"), "mdi:volume-off", True),
    ("dryStatus", casa_wd_text("raw_name.dryStatus", "Drying status"), "mdi:tumble-dryer", True),
    ("dryTime", casa_wd_text("raw_name.dryTime", "Drying time"), "mdi:timer-outline", True),
    ("remainingMainWashTime", casa_wd_text("raw_name.remainingMainWashTime", "Remaining main wash time"), "mdi:timer-outline", True),
    ("delayStatus", casa_wd_text("raw_name.delayStatus", "Delay flag"), "mdi:clock-outline", True),
    ("dryProgFlag", casa_wd_text("raw_name.dryProgFlag", "Drying programme flag"), "mdi:tumble-dryer", True),
    ("remainingStandbyTime", casa_wd_text("raw_name.remainingStandbyTime", "Remaining standby time"), "mdi:timer-outline", False),
    ("standbyTimeExtended", casa_wd_text("raw_name.standbyTimeExtended", "Standby extension indicator"), "mdi:timer-outline", False),
    ("airWashTempLevel", casa_wd_text("raw_name.airWashTempLevel", "i-Refresh temperature level"), "mdi:thermometer", False),
    ("airWashTime", casa_wd_text("raw_name.airWashTime", "i-Refresh time"), "mdi:timer-outline", False),
    ("washSpeed", casa_wd_text("raw_name.washSpeed", "Wash speed code"), "mdi:rotate-3d-variant", False),
    ("washerDryIntensity", casa_wd_text("raw_name.washerDryIntensity", "Wash/dry intensity"), "mdi:tune-variant", False),
    ("temp0to30", casa_wd_text("raw_name.temp0to30", "Temperature count 0-30 (shadow)"), "mdi:thermometer-low", False),
    ("temp40", casa_wd_text("raw_name.temp40", "Temperature count 40 (shadow)"), "mdi:thermometer", False),
    ("temp60to90", casa_wd_text("raw_name.temp60to90", "Temperature count 60-90 (shadow)"), "mdi:thermometer-high", False),
    # Additional catalogue-only keys (no duplicate rows for the five overlaps).
    *((field, f"i-Refresh {field}", "mdi:code-tags", False)
      for field in CATALOGUE_FIELDS if field.startswith("airWashPara")),
    ("dryOption", casa_wd_text("raw_name.dryOption", "Drying option code"), "mdi:tumble-dryer", False),
    ("dryTimeMM", casa_wd_text("raw_name.dryTimeMM", "Drying field dryTimeMM"), "mdi:timer-outline", False),
    ("energyLabel", casa_wd_text("raw_name.energyLabel", "Metadata energyLabel"), "mdi:tag-outline", False),
    ("programCluster", casa_wd_text("raw_name.programCluster", "Metadata programCluster"), "mdi:code-tags", False),
    ("programFamily", casa_wd_text("raw_name.programFamily", "Metadata programFamily"), "mdi:code-tags", False),
    ("remainingTime", casa_wd_text("raw_name.remainingTime", "Catalogue field remainingTime"), "mdi:timer-outline", False),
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


def _whole_count(value):
    number = _nonnegative(value)
    return int(number) if number is not None and number == int(number) else None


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
    if not supports_model(data):
        return {}
    # New engine snapshots carry only detached, validated cloud values. An
    # empty verified projection is authoritative, not a reason to fall back.
    # Older coordinators without the key remain explicitly provenance-unknown.
    if "casa_wd_verified_statistics" in data:
        return _mapping(data.get("casa_wd_verified_statistics"))
    return _mapping(data.get("statistics"))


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
        count = _whole_count(row.get("count"))
        # Accept only recognized catalogue-name namespaces, never arbitrary labels
        # or full payloads. Keep duplicate rows separate.
        if not isinstance(name, str) or not _PROGRAM_NAME.fullmatch(name) or count is None:
            continue
        result.append({"programName": name, "count": count})
    # Empty samples are valid zeroes, but a malformed non-empty sample is
    # not evidence that no programmes were used.
    return result if result or not payload else None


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
    return (valid, positive_max) if valid or not payload else None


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
            coordinator, appliance_id, f"raw_{field}", f"{name} {casa_wd_text('raw_name.suffix', '(raw data)')}", icon, enabled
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
            "source": casa_wd_text("diagnostic.source.shadow", "hOn shadow (last confirmed receipt)"),
            "received_at": at,
            "received_via": via,
        } if value is not None else {"field": self.field}


class HonCasaWdTechnicalSensor(_HonCasaWdDiagnostic):
    """Optional grouped low-level shadow fields; no raw payload or error duplicates."""
    def __init__(self, coordinator, appliance_id):
        super().__init__(
            coordinator, appliance_id, "technical_inventory",
            casa_wd_text("name.technical_inventory", "Technical telemetry inventory (diagnostic)"), "mdi:code-braces", False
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
            "source": casa_wd_text("diagnostic.source.shadow", "hOn shadow (last confirmed receipt)"),
            "audited_field_count": len(TECHNICAL_FIELDS),
            "observed_values": values,
            "withheld_fields": sorted(WITHHELD_TECHNICAL),
        }


# Native statistics sensors: fields known from the actual WD diagnostic source.
# Maintenance state is raw count + four raw API fields, not time-to-clean or %
# physical; no long-term state_class claimed. Three percentages explicitly
# validate 0..100. No arbitrary logs or complete payloads.
_STAT_ROWS = (
    ("programsCounter", casa_wd_text("stat_name.programsCounter", "hOn statistics count"), "mdi:counter", True),
    ("temp0to30", casa_wd_text("stat_name.temp0to30", "Wash distribution 0-30 degrees C"), "mdi:thermometer-low", True),
    ("temp40", casa_wd_text("stat_name.temp40", "Wash distribution 40 degrees C"), "mdi:thermometer", True),
    ("temp60to90", casa_wd_text("stat_name.temp60to90", "Wash distribution 60-90 degrees C"), "mdi:thermometer-high", True),
    ("filterCleaning", casa_wd_text("stat_name.filterCleaning", "Filter cleaning statistics (raw)"), "mdi:filter", False),
    ("drumCleaning", casa_wd_text("stat_name.drumCleaning", "Drum cleaning statistics (raw)"), "mdi:washing-machine", False),
    ("drawerCleaning", casa_wd_text("stat_name.drawerCleaning", "Drawer cleaning statistics (raw)"), "mdi:drawer", True),
    ("lastCheckup", casa_wd_text("stat_name.lastCheckup", "Last hOn check-up"), "mdi:calendar-check", True),
    ("mostUsedPrograms", casa_wd_text("stat_name.mostUsedPrograms", "Most used programmes (hOn sample)"), "mdi:format-list-numbered", True),
    ("loadingPercentage", casa_wd_text("stat_name.loadingPercentage", "Load readings (hOn sample)"), "mdi:weight", True),
    ("resultCode", casa_wd_text("stat_name.resultCode", "Statistics response code (raw)"), "mdi:code-tags", False),
)
_TEMP_KEYS = frozenset({"temp0to30", "temp40", "temp60to90"})
_MAINTENANCE_KEYS = frozenset({"filterCleaning", "drumCleaning", "drawerCleaning"})
_STAT_RECEIPT_KEY = "casa_wd_statistics_receipts"
_STAT_RECEIPT_SOURCES = ("statistics_v1", "statistics_v2", "maintenance")


def _connection_state(value):
    """Report known connected/disconnected values only, not a guessed state."""
    if isinstance(value, HonAttribute):
        value = value.value
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        value = value.strip().lower()
        if value in ("true", "1", "yes", "on"):
            return True
        if value in ("false", "0", "no", "off"):
            return False
    return None


def _statistic_connection(data):
    if "casa_wd_appliance_online" in data:
        value = data["casa_wd_appliance_online"]
        return value if type(value) is bool else None
    return _connection_state(_mapping(data.get("attributes")).get("available"))


def _statistic_receipt(data, field):
    """Describe a field's cloud response receipt, never HA's poll time.

    Temperature distribution is delivered as one nested top-level field.
    Missing/invalid receipt metadata cannot be promoted into a receipt; a value
    in the integration snapshot alone has unknown freshness. A known receipt
    does not establish the appliance measurement time or live telemetry.
    """
    key = "temperatureUsage" if field in _TEMP_KEYS else field
    receipt = _mapping(_mapping(data.get(_STAT_RECEIPT_KEY)).get(key))
    at = _timestamp(receipt.get("received_at"))
    source = receipt.get("source")
    result = {
        "data_status": "provenance_unknown",
        "cloud_receipt_at": None,
        "cloud_receipt_source": None,
        "appliance_online_at_receipt": None,
    }
    if (
        at is None
        or source not in _STAT_RECEIPT_SOURCES
        or ("retained" in receipt and type(receipt["retained"]) is not bool)
    ):
        return result
    connected = receipt.get("device_connected")
    result.update({
        "data_status": "retained_cache" if receipt.get("retained") is True else "cloud_receipt_known",
        "cloud_receipt_at": at.astimezone(timezone.utc).isoformat(),
        "cloud_receipt_source": source,
        "appliance_online_at_receipt": connected if type(connected) is bool else None,
    })
    return result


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
    def available(self):
        # Account/coordinator health and presence still apply. The connected
        # gate is for device telemetry and commands, not cloud statistics.
        return (
            supports_model(self._appliance_data)
            and self._present
            and self._statistic_value(_statistics(self._appliance_data)) is not None
        )

    @property
    def native_value(self):
        if not supports_model(self._appliance_data) or not self._present:
            return None
        return self._statistic_value(_statistics(self._appliance_data))

    def _statistic_value(self, statistics):
        if self.field == "programsCounter":
            return _whole_count(statistics.get(self.field))
        if self.field in _TEMP_KEYS:
            return _percentage(_nested(statistics, "temperatureUsage", "tempUsageStatistics", self.field))
        if self.field in _MAINTENANCE_KEYS:
            return _nonnegative(self._raw_maintenance(statistics)["count"])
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
        extra = {
            "source": casa_wd_text("diagnostic.source.statistics", "hOn statistics (integration cache)"),
            "field": self.field,
            "appliance_online": _statistic_connection(self._appliance_data),
            **_statistic_receipt(self._appliance_data, self.field),
        }
        if self.field in _MAINTENANCE_KEYS:
            extra.update(self._raw_maintenance(statistics))
            extra["interpretation"] = casa_wd_text("diagnostic.interpretation.maintenance", "Raw counts, not a verified threshold or due date")
        elif self.field == "mostUsedPrograms":
            extra["rows"] = _programme_rows(statistics)
            extra["interpretation"] = casa_wd_text("diagnostic.interpretation.programmes", "Returned sample; period unspecified")
        elif self.field == "loadingPercentage":
            counts = _load_counts(statistics)
            extra["records_with_positive_max"] = counts[1] if counts is not None else None
            extra["interpretation"] = casa_wd_text("diagnostic.interpretation.loading", "Number of readings, not fill percentage")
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
