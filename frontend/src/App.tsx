import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import type { ActivityEvent, Bulb, Scene } from './api'
import { ActivityLog } from './components/ActivityLog'
import { BulbCard } from './components/BulbCard'
import { ScenePanel } from './components/ScenePanel'
import './App.css'

const POLL_MS = 15000 // bulbs also change from the remote or the vendor app

export default function App() {
  const [bulbs, setBulbs] = useState<Bulb[]>([])
  const [scenes, setScenes] = useState<Scene[]>([])
  const [events, setEvents] = useState<ActivityEvent[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [scanning, setScanning] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  const fail = useCallback((text: string) => setMessage(text), [])

  const refreshEvents = useCallback(() => {
    api.events().then(setEvents).catch(() => undefined)
  }, [])

  const refresh = useCallback(async () => {
    try {
      const [nextBulbs, nextScenes, nextEvents] = await Promise.all([
        api.bulbs(),
        api.scenes(),
        api.events(),
      ])
      setBulbs(nextBulbs)
      setScenes(nextScenes)
      setEvents(nextEvents)
    } catch (error) {
      fail(`Cannot reach the API: ${(error as Error).message}`)
    } finally {
      setLoading(false)
    }
  }, [fail])

  useEffect(() => {
    // First load. The state is set from the promise, not synchronously, but
    // the rule cannot see through the async call.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refresh().catch(() => undefined)
  }, [refresh])

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh()
    }, POLL_MS)
    return () => window.clearInterval(timer)
  }, [refresh])

  useEffect(() => {
    if (!message) return
    const timer = window.setTimeout(() => setMessage(null), 6000)
    return () => window.clearTimeout(timer)
  }, [message])

  function replace(bulb: Bulb) {
    setBulbs((previous) =>
      previous.map((item) => (item.device_id === bulb.device_id ? bulb : item)),
    )
    refreshEvents()
  }

  async function scan() {
    setScanning(true)
    try {
      setBulbs(await api.discover())
      refreshEvents()
    } catch (error) {
      fail((error as Error).message)
    } finally {
      setScanning(false)
    }
  }

  async function forget(deviceId: string) {
    try {
      await api.forget(deviceId)
      setBulbs((previous) => previous.filter((bulb) => bulb.device_id !== deviceId))
      setSelected((previous) => previous.filter((id) => id !== deviceId))
      refreshEvents()
    } catch (error) {
      fail((error as Error).message)
    }
  }

  const targets = selected.filter((id) => bulbs.some((bulb) => bulb.device_id === id))

  async function groupPower(power: 'on' | 'off') {
    const wanted = targets.length
      ? targets
      : bulbs.filter((bulb) => bulb.online).map((bulb) => bulb.device_id)
    const results = await Promise.allSettled(wanted.map((id) => api.power(id, power)))
    for (const result of results) {
      if (result.status === 'fulfilled') replace(result.value)
    }
    const failed = results.filter((result) => result.status === 'rejected').length
    if (failed) fail(`${failed} bulb(s) did not answer`)
  }

  async function applyScene(scene: Scene) {
    try {
      const results = await api.applyScene(scene.id, targets.length ? targets : null)
      const failed = results.filter((result) => !result.ok)
      if (failed.length) fail(`${scene.name}: ${failed[0].error}`)
      setBulbs(await api.bulbs())
      refreshEvents()
    } catch (error) {
      fail((error as Error).message)
    }
  }

  async function captureScene(name: string, deviceId: string) {
    try {
      await api.captureScene(name, deviceId)
      setScenes(await api.scenes())
      refreshEvents()
    } catch (error) {
      fail((error as Error).message)
    }
  }

  async function deleteScene(scene: Scene) {
    try {
      await api.deleteScene(scene.id)
      setScenes((previous) => previous.filter((item) => item.id !== scene.id))
    } catch (error) {
      fail((error as Error).message)
    }
  }

  const online = bulbs.filter((bulb) => bulb.online).length

  return (
    <div className="app">
      <header className="top">
        <div>
          <h1>Yeelight</h1>
          <p className="muted small">
            {loading
              ? 'Reading bulbs…'
              : `${online} of ${bulbs.length} bulb(s) online${
                  targets.length ? ` · ${targets.length} selected` : ''
                }`}
          </p>
        </div>
        <div className="actions">
          <button onClick={() => void groupPower('on')} disabled={!online}>
            All on
          </button>
          <button onClick={() => void groupPower('off')} disabled={!online}>
            All off
          </button>
          <button onClick={() => void refresh()}>Refresh</button>
          <button className="primary" onClick={() => void scan()} disabled={scanning}>
            {scanning ? 'Searching…' : 'Discover'}
          </button>
        </div>
      </header>

      {message && (
        <div className="toast" role="alert" onClick={() => setMessage(null)}>
          {message}
        </div>
      )}

      {!loading && bulbs.length === 0 && (
        <section className="panel empty">
          <h2>No bulbs yet</h2>
          <p className="muted">
            Enable <b>LAN Control</b> for each bulb in the Yeelight app, then run a discovery.
          </p>
          <button className="primary" onClick={() => void scan()} disabled={scanning}>
            {scanning ? 'Searching…' : 'Discover'}
          </button>
        </section>
      )}

      <div className="grid">
        {bulbs.map((bulb) => (
          <BulbCard
            key={bulb.device_id}
            bulb={bulb}
            selected={selected.includes(bulb.device_id)}
            onSelect={(deviceId, isSelected) =>
              setSelected((previous) =>
                isSelected ? [...previous, deviceId] : previous.filter((id) => id !== deviceId),
              )
            }
            onChange={replace}
            onRemove={(deviceId) => void forget(deviceId)}
            onError={fail}
          />
        ))}
      </div>

      <div className="panels">
        <ScenePanel
          scenes={scenes}
          bulbs={bulbs}
          targets={targets}
          onApply={(scene) => void applyScene(scene)}
          onCapture={(name, deviceId) => void captureScene(name, deviceId)}
          onDelete={(scene) => void deleteScene(scene)}
        />
        <ActivityLog events={events} bulbs={bulbs} />
      </div>
    </div>
  )
}
