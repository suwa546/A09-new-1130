package jp.belong.inspection.inspector

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.sin
import kotlin.math.sqrt

data class AudioLoopbackResult(
    val speakerResult: String,
    val speakerDetail: String,
    val microphoneResult: String,
    val microphoneDetail: String
)

/**
 * スピーカーから 1000Hz サイン波トーンを再生しながらマイクで同時録音し、
 * Goertzel アルゴリズムで 1000Hz 成分と周辺雑音の SNR を算出して
 * スピーカー・マイクの動作を自動判定する（スライド46・52のAndroid自動テスト対応）。
 */
object AudioLoopbackInspector {

    private const val SAMPLE_RATE = 44100
    private const val TARGET_FREQ_HZ = 1000.0
    private const val NOISE_REF_FREQ_HZ = 1750.0
    private const val DURATION_MS = 900

    @SuppressLint("MissingPermission")
    suspend fun runTest(context: Context): AudioLoopbackResult = withContext(Dispatchers.Default) {
        val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        val prevVolume = audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
        val maxVolume = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC)

        val numSamples = (SAMPLE_RATE * DURATION_MS) / 1000
        val tonePcm = ShortArray(numSamples) { i ->
            val angle = 2.0 * PI * TARGET_FREQ_HZ * i / SAMPLE_RATE
            (sin(angle) * Short.MAX_VALUE * 0.65).toInt().toShort()
        }

        val minRecBuf = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (minRecBuf <= 0) {
            return@withContext AudioLoopbackResult(
                speakerResult = "UNKNOWN",
                speakerDetail = "録音バッファ初期化不可",
                microphoneResult = "UNKNOWN",
                microphoneDetail = "AudioRecord初期化不可"
            )
        }

        val recorder = AudioRecord(
            MediaRecorder.AudioSource.MIC,
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            maxOf(minRecBuf * 2, numSamples * 2)
        )
        if (recorder.state != AudioRecord.STATE_INITIALIZED) {
            recorder.release()
            return@withContext AudioLoopbackResult(
                speakerResult = "UNKNOWN",
                speakerDetail = "マイク権限未許可または未初期化",
                microphoneResult = "FAIL",
                microphoneDetail = "マイク初期化失敗"
            )
        }

        val track = AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setBufferSizeInBytes(tonePcm.size * 2)
            .setTransferMode(AudioTrack.MODE_STATIC)
            .build()

        val recorded = ShortArray(numSamples)
        try {
            audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, (maxVolume * 0.7).toInt().coerceAtLeast(1), 0)
            track.write(tonePcm, 0, tonePcm.size)
            recorder.startRecording()
            track.play()

            var offset = 0
            while (offset < recorded.size) {
                val read = recorder.read(recorded, offset, recorded.size - offset)
                if (read <= 0) break
                offset += read
            }
        } catch (e: Exception) {
            return@withContext AudioLoopbackResult(
                speakerResult = "UNKNOWN",
                speakerDetail = "音声再生エラー: ${e.message}",
                microphoneResult = "UNKNOWN",
                microphoneDetail = "録音エラー: ${e.message}"
            )
        } finally {
            runCatching { track.stop() }
            runCatching { track.release() }
            runCatching { recorder.stop() }
            runCatching { recorder.release() }
            runCatching { audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, prevVolume, 0) }
        }

        // 先頭・末尾の過渡区間を除いた中央データで解析
        val start = recorded.size / 5
        val slice = recorded.copyOfRange(start, recorded.size - start)
        val rms = computeRms(slice)
        val targetMag = goertzelMagnitude(slice, TARGET_FREQ_HZ)
        val noiseMag = goertzelMagnitude(slice, NOISE_REF_FREQ_HZ).coerceAtLeast(1e-6)
        val snrDb = 20.0 * log10((targetMag + 1e-6) / noiseMag)

        val micActive = rms > 80.0
        val toneDetected = micActive && snrDb >= 10.0

        val speakerRes = if (toneDetected) "PASS" else "FAIL"
        val micRes = if (micActive) "PASS" else "FAIL"

        AudioLoopbackResult(
            speakerResult = speakerRes,
            speakerDetail = "1000Hz SNR=%.1fdB (RMS=%.0f)".format(snrDb, rms),
            microphoneResult = micRes,
            microphoneDetail = if (toneDetected) {
                "1000Hz集音確認OK (SNR=%.1fdB)".format(snrDb)
            } else {
                "集音レベル RMS=%.0f / SNR=%.1fdB".format(rms, snrDb)
            }
        )
    }

    private fun computeRms(samples: ShortArray): Double {
        if (samples.isEmpty()) return 0.0
        var sumSq = 0.0
        for (s in samples) {
            val d = s.toDouble()
            sumSq += d * d
        }
        return sqrt(sumSq / samples.size)
    }

    private fun goertzelMagnitude(samples: ShortArray, targetFreq: Double): Double {
        val n = samples.size
        val k = (0.5 + (n * targetFreq) / SAMPLE_RATE).toInt()
        val omega = (2.0 * PI * k) / n
        val coeff = 2.0 * cos(omega)
        var q0: Double
        var q1 = 0.0
        var q2 = 0.0
        for (s in samples) {
            q0 = coeff * q1 - q2 + s.toDouble()
            q2 = q1
            q1 = q0
        }
        val power = q1 * q1 + q2 * q2 - q1 * q2 * coeff
        return sqrt(power.coerceAtLeast(0.0)) / n
    }
}
