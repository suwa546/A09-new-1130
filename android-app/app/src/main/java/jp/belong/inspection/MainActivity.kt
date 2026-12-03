package jp.belong.inspection

import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import android.widget.Button
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import jp.belong.inspection.inspector.AudioLoopbackInspector
import jp.belong.inspection.inspector.BatteryInspector
import jp.belong.inspection.inspector.DeviceInfoInspector
import jp.belong.inspection.model.InspectionPayload
import jp.belong.inspection.network.ResultReporter
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * 中古スマホ Android内部検査アプリ メイン画面。
 * PC側ADBから `--ei inspection_id <ID> --es callback_url <URL> --ez auto_run true` で起動されると、
 * 自動でバッテリー・端末情報・スピーカー/マイクのループバック検査を実行してPCへ結果を返す。
 */
class MainActivity : AppCompatActivity() {

    private val scope = CoroutineScope(Dispatchers.Main + Job())

    private lateinit var tvStatus: TextView
    private lateinit var tvResult: TextView
    private lateinit var btnRun: Button

    private var inspectionId: Int = -1
    private var callbackUrl: String? = null
    private var autoRun: Boolean = false

    private val requestPermissionsLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            runInspection()
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        tvStatus = findViewById(R.id.tvStatus)
        tvResult = findViewById(R.id.tvResult)
        btnRun = findViewById(R.id.btnRunInspection)

        inspectionId = intent.getIntExtra("inspection_id", -1)
        callbackUrl = intent.getStringExtra("callback_url")
        autoRun = intent.getBooleanExtra("auto_run", false)

        btnRun.setOnClickListener { ensurePermissionsAndRun() }

        if (autoRun) {
            ensurePermissionsAndRun()
        } else {
            tvStatus.text = "待機中（検査PCからの自動起動、または下のボタンで開始）"
        }
    }

    private fun ensurePermissionsAndRun() {
        val needed = listOf(Manifest.permission.RECORD_AUDIO).filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (needed.isNotEmpty()) {
            requestPermissionsLauncher.launch(needed.toTypedArray())
        } else {
            runInspection()
        }
    }

    private fun runInspection() {
        btnRun.isEnabled = false
        tvStatus.text = "内部検査を実行中…（スピーカーからテスト音が鳴ります）"

        scope.launch {
            val device = DeviceInfoInspector.inspect(this@MainActivity)
            val battery = BatteryInspector.inspect(this@MainActivity)
            val audio = AudioLoopbackInspector.runTest(this@MainActivity)

            val payload = InspectionPayload(
                serialNumber = null,
                modelName = device.modelName,
                capacityGb = device.capacityGb,
                osVersion = device.osVersion,
                batteryPct = battery.batteryPct,
                cycleCount = battery.cycleCount,
                batteryHealthStatus = "${battery.healthLabel} / 残量${battery.levelPercent}% / ${battery.temperatureC}℃",
                speakerResult = audio.speakerResult,
                speakerDetail = audio.speakerDetail,
                microphoneResult = audio.microphoneResult,
                microphoneDetail = audio.microphoneDetail,
                felicaSupported = device.felicaSupported,
                extraItems = device.extraItems
            )

            val report = ResultReporter.report(this@MainActivity, payload, callbackUrl)

            tvStatus.text = if (report.httpSent) {
                "検査完了・検査PCへ送信しました（検査ID: $inspectionId）"
            } else {
                "検査完了・結果JSONを保存しました（PC側ADBで自動取得）"
            }
            tvResult.text = buildString {
                appendLine("機種: ${device.modelName} (${device.capacityGb}GB)")
                appendLine("OS: ${device.osVersion}")
                appendLine("バッテリー最大容量: ${battery.batteryPct?.let { "$it%" } ?: "取得不可"}")
                appendLine("充放電回数: ${battery.cycleCount?.let { "${it}回" } ?: "取得不可"}")
                appendLine("バッテリー状態: ${battery.healthLabel}")
                appendLine("スピーカー: ${audio.speakerResult} (${audio.speakerDetail})")
                appendLine("マイク: ${audio.microphoneResult} (${audio.microphoneDetail})")
                appendLine("おサイフケータイ対応: ${if (device.felicaSupported) "対応" else "非対応"}")
                appendLine("---")
                appendLine("保存先: ${report.savedFilePath}")
                appendLine("送信状態: ${report.httpMessage}")
            }
            btnRun.isEnabled = true
        }
    }
}
