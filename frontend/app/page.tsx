import CyberMonitor from '@/components/cyber-monitor'
import AuthGate from '@/components/auth-gate'

export default function Page() {
  return (
    <AuthGate>
      <CyberMonitor />
    </AuthGate>
  )
}
