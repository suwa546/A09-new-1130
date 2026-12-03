package jp.belong.inspection.inspector

import android.content.Context
import android.content.pm.PackageManager
import android.hardware.Sensor
import android.hardware.SensorManager
import android.os.Build
import android.os.Environment
import android.os.StatFs
import jp.belong.inspection.model.ExtraCheckItem
import kotlin.math.abs

data class DeviceBasicInfo(
    val modelName: String,
    val capacityGb: Int,
    val osVersion: String,
    val felicaSupported: Boolean,
    val extraItems: List<ExtraCheckItem>
)

/**
 * Android端末の基本情報・おサイフケータイ対応・搭載センサー類を収集する。
 */
object DeviceInfoInspector {

    private val STORAGE_TIERS = listOf(16, 32, 64, 128, 256, 512, 1024, 2048)

    fun inspect(context: Context): DeviceBasicInfo {
        val manufacturer = Build.MANUFACTURER ?: ""
        val model = Build.MODEL ?: "Android"
        val modelName = if (model.lowercase().startsWith(manufacturer.lowercase())) {
            model
        } else {
            "$manufacturer $model".trim()
        }

        val osVersion = "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})"

        val stat = StatFs(Environment.getDataDirectory().path)
        val totalBytes = stat.totalBytes
        val estGb = (totalBytes.toDouble() / 1e9) * 1.12
        val capacityGb = STORAGE_TIERS.minBy { abs(it - estGb) }

        val pm = context.packageManager
        val felicaSupported = pm.hasSystemFeature(PackageManager.FEATURE_NFC_HOST_CARD_EMULATION_NFCF) ||
            hasPackage(pm, "com.felicanetworks.mfc")

        val sensorManager = context.getSystemService(Context.SENSOR_SERVICE) as SensorManager
        val hasProximity = sensorManager.getDefaultSensor(Sensor.TYPE_PROXIMITY) != null

        val extra = mutableListOf<ExtraCheckItem>()
        if (!hasProximity) {
            extra.add(
                ExtraCheckItem(
                    itemCode = "PROXIMITY_SENSOR",
                    result = "NA",
                    valueText = "近接センサー非搭載",
                    note = "SensorManager確認"
                )
            )
        }

        return DeviceBasicInfo(
            modelName = modelName,
            capacityGb = capacityGb,
            osVersion = osVersion,
            felicaSupported = felicaSupported,
            extraItems = extra
        )
    }

    private fun hasPackage(pm: PackageManager, pkg: String): Boolean {
        return try {
            pm.getPackageInfo(pkg, 0)
            true
        } catch (_: Exception) {
            false
        }
    }
}
