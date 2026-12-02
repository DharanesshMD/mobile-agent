package ai.mobileagent.client

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * A small "Assistant is using this phone · Stop" pill drawn over every app while the agent controls the screen, so whoever holds the phone
 * sees it at once and can stop it with one tap (the notification's Stop is easy to miss in a silent notification).
 *
 * It is taken off the screen for the length of every operation (a tap, a swipe, a screenshot) and put back between them: a tap the agent
 * sends can never land on the pill, and the pill never shows in the screenshots the model reads. Needs "Display over other apps", which the
 * setup checklist already asks for; without it nothing is drawn and the notification stays the only Stop.
 */
object ControlPill {
    private val main = Handler(Looper.getMainLooper())
    private var view: View? = null
    private var wanted = false

    private fun onMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) { block(); return }
        val done = CountDownLatch(1)
        main.post { try { block() } finally { done.countDown() } }
        done.await(500, TimeUnit.MILLISECONDS)
    }

    private fun dp(c: Context, v: Int) = (v * c.resources.displayMetrics.density).toInt()

    private fun build(c: Context): View {
        val row = LinearLayout(c).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(c, 14), dp(c, 6), dp(c, 6), dp(c, 6))
            background = GradientDrawable().apply { cornerRadius = dp(c, 24).toFloat(); setColor(Color.argb(235, 26, 18, 6)); setStroke(dp(c, 1), Color.rgb(0xF0, 0xA4, 0x3A)) }
            contentDescription = "Mobile Agent is using this phone"
        }
        row.addView(TextView(c).apply { text = "Assistant is using this phone"; textSize = 14f; setTextColor(Color.WHITE) })
        row.addView(Button(c).apply {
            text = "Stop"
            textSize = 14f
            minWidth = dp(c, 64)
            minimumHeight = dp(c, 40)
            setOnClickListener { AgentService.stop(c) }
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginStart = dp(c, 10) })
        return row
    }

    /** The agent took control (or finished one operation and is thinking about the next): show the pill. */
    fun show(context: Context) {
        val c = context.applicationContext
        onMain {
            wanted = true
            if (view != null || !Settings.canDrawOverlays(c)) return@onMain
            val lp = WindowManager.LayoutParams(
                WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
                PixelFormat.TRANSLUCENT,
            ).apply { gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL; y = dp(c, 48) }
            val v = build(c)
            runCatching { c.getSystemService(WindowManager::class.java).addView(v, lp); view = v }
        }
    }

    /** Off the screen right now (synchronously), for the length of one operation; [show] puts it back. */
    fun hideForOp(context: Context) {
        val c = context.applicationContext
        onMain {
            view?.let { v -> runCatching { c.getSystemService(WindowManager::class.java).removeViewImmediate(v) } }
            view = null
        }
    }

    /** After an operation: back on screen only if the agent is still in control. */
    fun restore(context: Context) { if (wanted) show(context) }

    /** The agent let go of the phone (idle, stopped, disconnected). */
    fun remove(context: Context) {
        onMain { wanted = false }
        hideForOp(context)
    }
}
