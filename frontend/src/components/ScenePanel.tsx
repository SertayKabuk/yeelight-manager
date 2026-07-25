import { useState } from 'react'
import type { Bulb, Scene } from '../api'
import { intToHex, kelvinToHex } from '../color'

interface Props {
  scenes: Scene[]
  bulbs: Bulb[]
  targets: string[] // empty means every known bulb
  onApply: (scene: Scene) => void
  onCapture: (name: string, deviceId: string) => void
  onDelete: (scene: Scene) => void
}

function sceneColor(scene: Scene): string {
  if (scene.mode === 'ct') return kelvinToHex(scene.ct ?? 4000)
  if (scene.mode === 'color') return intToHex(scene.rgb ?? 0)
  return `hsl(${scene.hue ?? 0} ${scene.sat ?? 100}% 50%)`
}

function describe(scene: Scene): string {
  if (scene.mode === 'ct') return `${scene.ct} K · ${scene.brightness}%`
  if (scene.mode === 'color') return `${intToHex(scene.rgb ?? 0)} · ${scene.brightness}%`
  return `hue ${scene.hue}° sat ${scene.sat}% · ${scene.brightness}%`
}

export function ScenePanel({ scenes, bulbs, targets, onApply, onCapture, onDelete }: Props) {
  const online = bulbs.filter((bulb) => bulb.online)
  const [name, setName] = useState('')
  const [source, setSource] = useState('')
  const from = source || online[0]?.device_id || ''

  return (
    <section className="panel">
      <h2>Scenes</h2>
      <p className="muted small">
        Applying goes to{' '}
        {targets.length === 0 ? 'every bulb' : `${targets.length} selected bulb(s)`}.
      </p>

      {scenes.length === 0 && <p className="muted">Nothing saved yet — capture a bulb below.</p>}

      <ul className="scenes">
        {scenes.map((scene) => (
          <li key={scene.id}>
            <span className="dot" style={{ background: sceneColor(scene) }} aria-hidden />
            <span className="grow">
              <b>{scene.name}</b>
              <span className="muted small"> {describe(scene)}</span>
            </span>
            <button onClick={() => onApply(scene)}>Apply</button>
            <button className="ghost" aria-label={`delete ${scene.name}`} onClick={() => onDelete(scene)}>
              ×
            </button>
          </li>
        ))}
      </ul>

      <form
        className="capture"
        onSubmit={(event) => {
          event.preventDefault()
          if (!name.trim() || !from) return
          onCapture(name.trim(), from)
          setName('')
        }}
      >
        <input
          placeholder="Scene name"
          value={name}
          onChange={(event) => setName(event.target.value)}
          aria-label="scene name"
        />
        <select value={from} onChange={(event) => setSource(event.target.value)} aria-label="capture from">
          {online.map((bulb) => (
            <option key={bulb.device_id} value={bulb.device_id}>
              from {bulb.label}
            </option>
          ))}
        </select>
        <button type="submit" disabled={!name.trim() || !from}>
          Capture
        </button>
      </form>
    </section>
  )
}
