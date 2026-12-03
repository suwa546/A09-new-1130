package jp.belong.inspection.network

import android.content.Context
import jp.belong.inspection.model.InspectionPayload
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

data class ReportStatus(
    val savedFilePath: String,
    val httpSent: Boolean,
    val httpMessage: String
)

/**
 * 検査結果を以下の2経路で検査PCへ連携する：
 * 1. アプリ外部領域 `inspection_result.json` へ保存（ADBでPC側から確実に読み取り可能）
 * 2. `adb reverse tcp:8000 tcp:8000` 経由またはLAN経由でPC側FastAPIへHTTP POST送信
 */
object ResultReporter {

    suspend fun report(
        context: Context,
        payload: InspectionPayload,
        callbackUrl: String?
    ): ReportStatus = withContext(Dispatchers.IO) {
        val json = payload.toJsonString()
        val outFile = File(context.getExternalFilesDir(null), "inspection_result.json")
        outFile.writeText(json, Charsets.UTF_8)

        if (callbackUrl.isNullOrBlank()) {
            return@withContext ReportStatus(
                savedFilePath = outFile.absolutePath,
                httpSent = false,
                httpMessage = "callback_url未指定（ADBファイル取得待機）"
            )
        }

        try {
            val conn = (URL(callbackUrl).openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 5000
                readTimeout = 5000
                doOutput = true
                setRequestProperty("Content-Type", "application/json; charset=utf-8")
            }
            conn.outputStream.use { it.write(json.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            conn.disconnect()
            ReportStatus(
                savedFilePath = outFile.absolutePath,
                httpSent = code in 200..299,
                httpMessage = "HTTP $code"
            )
        } catch (e: Exception) {
            ReportStatus(
                savedFilePath = outFile.absolutePath,
                httpSent = false,
                httpMessage = "HTTP送信スキップ（ADBファイル経由で取得可能）: ${e.message}"
            )
        }
    }
}
