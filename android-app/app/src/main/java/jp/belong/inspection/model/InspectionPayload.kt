package jp.belong.inspection.model

import org.json.JSONArray
import org.json.JSONObject

data class ExtraCheckItem(
    val itemCode: String,
    val result: String,
    val valueText: String? = null,
    val note: String? = null
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("item_code", itemCode)
        put("result", result)
        if (valueText != null) put("value_text", valueText)
        if (note != null) put("note", note)
    }
}

/**
 * PC側 FastAPI (`POST /api/android/inspections/{id}/app-result`) の
 * CompanionAppPayload スキーマと完全一致するデータモデル。
 */
data class InspectionPayload(
    val serialNumber: String?,
    val modelName: String?,
    val capacityGb: Int?,
    val osVersion: String?,
    val batteryPct: Int?,
    val cycleCount: Int?,
    val batteryHealthStatus: String?,
    val speakerResult: String,
    val speakerDetail: String?,
    val microphoneResult: String,
    val microphoneDetail: String?,
    val felicaSupported: Boolean,
    val extraItems: List<ExtraCheckItem> = emptyList()
) {
    fun toJsonString(): String {
        val root = JSONObject().apply {
            if (serialNumber != null) put("serial_number", serialNumber)
            if (modelName != null) put("model_name", modelName)
            if (capacityGb != null) put("capacity_gb", capacityGb)
            if (osVersion != null) put("os_version", osVersion)
            if (batteryPct != null) put("battery_pct", batteryPct)
            if (cycleCount != null) put("cycle_count", cycleCount)
            if (batteryHealthStatus != null) put("battery_health_status", batteryHealthStatus)
            put("speaker_result", speakerResult)
            if (speakerDetail != null) put("speaker_detail", speakerDetail)
            put("microphone_result", microphoneResult)
            if (microphoneDetail != null) put("microphone_detail", microphoneDetail)
            put("felica_supported", felicaSupported)
            val arr = JSONArray()
            extraItems.forEach { arr.put(it.toJson()) }
            put("extra_items", arr)
        }
        return root.toString(2)
    }
}
