package jp.belong.inspection.inspector

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build
import java.io.File

data class BatteryInfoResult(
    val batteryPct: Int?,
    val cycleCount: Int?,
    val healthLabel: String,
    val levelPercent: Int,
    val temperatureC: Double,
    val isCharging: Boolean
)

/**
 * バッテリー劣化度（最大容量率）・充放電回数・健康状態を取得する。
 * Android 14 (API 34) 以降の BatteryManager.EXTRA_CYCLE_COUNT に対応し、
 * 機種によっては sysfs からの読み取りもフォールバック試行する。
 */
object BatteryInspector {

    fun inspect(context: Context): BatteryInfoResult {
        val intent = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val levelPct = if (level >= 0 && scale > 0) (level * 100) / scale else -1

        val tempRaw = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0
        val tempC = tempRaw / 10.0

        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL

        val health = intent?.getIntExtra(BatteryManager.EXTRA_HEALTH, BatteryManager.BATTERY_HEALTH_UNKNOWN)
            ?: BatteryManager.BATTERY_HEALTH_UNKNOWN
        val healthLabel = when (health) {
            BatteryManager.BATTERY_HEALTH_GOOD -> "良好 (GOOD)"
            BatteryManager.BATTERY_HEALTH_OVERHEAT -> "過熱 (OVERHEAT)"
            BatteryManager.BATTERY_HEALTH_DEAD -> "劣化・故障 (DEAD)"
            BatteryManager.BATTERY_HEALTH_OVER_VOLTAGE -> "過電圧 (OVER_VOLTAGE)"
            BatteryManager.BATTERY_HEALTH_COLD -> "低温 (COLD)"
            else -> "不明"
        }

        // Android 14+ 公式充放電回数
        var cycleCount: Int? = null
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val rawCycle = intent?.getIntExtra(BatteryManager.EXTRA_CYCLE_COUNT, -1) ?: -1
            if (rawCycle >= 0) {
                cycleCount = rawCycle
            }
        }
        if (cycleCount == null) {
            cycleCount = readSysfsInt("/sys/class/power_supply/battery/cycle_count")
        }

        // 最大容量率（%）の推定（sysfs charge_full / charge_full_design）
        var maxCapacityPct: Int? = null
        val chargeFull = readSysfsInt("/sys/class/power_supply/battery/charge_full")
        val chargeDesign = readSysfsInt("/sys/class/power_supply/battery/charge_full_design")
        if (chargeFull != null && chargeDesign != null && chargeDesign > 0) {
            val ratio = ((chargeFull.toDouble() / chargeDesign.toDouble()) * 100.0).toInt()
            if (ratio in 1..110) {
                maxCapacityPct = ratio.coerceAtMost(100)
            }
        }

        return BatteryInfoResult(
            batteryPct = maxCapacityPct,
            cycleCount = cycleCount,
            healthLabel = healthLabel,
            levelPercent = levelPct,
            temperatureC = tempC,
            isCharging = isCharging
        )
    }

    private fun readSysfsInt(path: String): Int? {
        return try {
            val file = File(path)
            if (file.exists() && file.canRead()) {
                file.readText().trim().toIntOrNull()
            } else {
                null
            }
        } catch (_: Exception) {
            null
        }
    }
}
