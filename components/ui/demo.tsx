import { WebGLShader } from "@/components/ui/web-gl-shader"
import { LiquidButton } from "@/components/ui/liquid-glass-button"

export default function DemoOne() {
  return (
    <div className="relative flex w-full flex-col items-center justify-center overflow-hidden">
      <WebGLShader /> 
      <div className="relative border border-[#27272a] p-2 w-full mx-auto max-w-4xl rounded-2xl backdrop-blur-xl bg-[#090b13]/55">
        <main className="relative border border-[#27272a] py-12 px-6 rounded-xl overflow-hidden text-center bg-gradient-to-b from-[#00D9FF]/10 to-transparent">
          <div className="mb-6 inline-flex items-center justify-center gap-2 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-4 py-1.5 text-xs font-semibold uppercase tracking-wider text-emerald-400">
            <span className="relative flex h-2 w-2 items-center justify-center">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75"></span>
              <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500"></span>
            </span>
            <span>Real-Time Biometric Link Active</span>
          </div>

          <h1 className="mb-4 text-center font-extrabold tracking-tighter text-4xl sm:text-6xl md:text-7xl">
            <span className="bg-gradient-to-r from-[#00D9FF] via-[#38BDF8] to-[#818CF8] bg-clip-text text-transparent">Vital Sense </span>
            <span className="text-white">Intelligence</span>
          </h1>

          <p className="mx-auto max-w-2xl text-center text-sm sm:text-base text-slate-400 mb-8 leading-relaxed">
            Continuous biometric telemetry, instant emergency contact alerts, automated medication timetables, and AI-powered clinical wellness insights.
          </p>
          
          <div className="flex flex-wrap items-center justify-center gap-4 mb-8"> 
            <LiquidButton className="text-white border border-white/20 rounded-full" size={"xl"}>
              Record Vitals Now ➔
            </LiquidButton>
          </div>

          <div className="flex flex-wrap items-center justify-center gap-6 pt-4 border-t border-white/10 text-xs text-slate-400">
            <span>❤️ 24/7 Heart &amp; SpO2 Telemetry</span>
            <span>🚨 Automatic Email &amp; SMS Dispatch</span>
            <span>🤖 OpenAI Clinical Diagnostics</span>
          </div>
        </main>
      </div>
    </div>
  )
}
