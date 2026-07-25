import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import type { Bulb } from '../api'
import { CT_MAX, CT_MIN, bulbColor, ctGradient, intToHex, PRESETS } from '../color'

interface Props {
  bulb: Bulb
  selected: boolean
  onSelect: (deviceId: string, selected: boolean) => void
  onChange: (bulb: Bulb) => void
  onRemove: (deviceId: string) => void
  onError: (message: string) => void
}

const TIMERS = [
  { label: 'no timer', minutes: 0 },
  { label: '15 min', minutes: 15 },
  { label: '30 min', minutes: 30 },
  { label: '60 min', minutes: 60 },
]

export function BulbCard({ bulb, selected, onSelect, onChange, onRemove, onError }: Props) {
  const state = bulb.state
  const [busy, setBusy] = useState(false)
  const [label, setLabel] = useState(bulb.label)
  const [tab, setTab] = useState<'color' | 'white'>(state?.color_mode === 2 ? 'white' : 'color')
  // Slider positions are held locally so dragging stays smooth while the
  // bulb catches up; they resync whenever a reply lands.
  const [brightness, setBrightness] = useState(state?.brightness ?? 100)
  const [kelvin, setKelvin] = useState(state?.ct ?? 4000)
  const debounce = useRef<number | undefined>(undefined)

  // Adopt the device's values when they actually change — comparing values
  // rather than object identity keeps the 15 s poll from clobbering a label
  // being typed or a slider being dragged.
  const latest = { label: bulb.label, brightness: state?.brightness ?? 100, ct: state?.ct ?? 4000 }
  const [synced, setSynced] = useState(latest)
  if (
    latest.label !== synced.label ||
    latest.brightness !== synced.brightness ||
    latest.ct !== synced.ct
  ) {
    setSynced(latest)
    setLabel(latest.label)
    setBrightness(latest.brightness)
    setKelvin(latest.ct)
  }

  async function run(action: () => Promise<Bulb>) {
    setBusy(true)
    try {
      onChange(await action())
    } catch (error) {
      onError(`${bulb.label}: ${(error as Error).message}`)
    } finally {
      setBusy(false)
    }
  }

  /** Sliders fire continuously; the bulb allows only 60 commands a minute. */
  function schedule(action: () => Promise<Bulb>) {
    window.clearTimeout(debounce.current)
    debounce.current = window.setTimeout(() => void run(action), 200)
  }

  useEffect(() => () => window.clearTimeout(debounce.current), [])

  if (!state) {
    return (
      <article className="card offline">
        <header>
          <h2>{bulb.label}</h2>
          <span className="badge offline">offline</span>
        </header>
        <p className="muted">
          {bulb.ip} — {bulb.error ?? 'no answer'}
        </p>
        <p className="muted small">
          Check that the bulb has power and that LAN Control is still enabled.
        </p>
        <footer>
          <button onClick={() => void run(() => api.power(bulb.device_id, 'on'))}>Retry</button>
          <button className="ghost" onClick={() => onRemove(bulb.device_id)}>
            Forget
          </button>
        </footer>
      </article>
    )
  }

  const glow = bulbColor(state.color_mode, state.rgb, state.ct)

  return (
    <article className={`card${state.power ? '' : ' powered-off'}${busy ? ' busy' : ''}`}>
      <header>
        <span
          className="lamp"
          style={{ background: glow, opacity: state.power ? 0.35 + state.brightness / 150 : 0.12 }}
          aria-hidden
        />
        <input
          className="label"
          value={label}
          aria-label="bulb name"
          onChange={(event) => setLabel(event.target.value)}
          onBlur={() => {
            if (label !== bulb.label) void run(() => api.rename(bulb.device_id, { label }))
          }}
          onKeyDown={(event) => event.key === 'Enter' && event.currentTarget.blur()}
        />
        <label className="select">
          <input
            type="checkbox"
            checked={selected}
            onChange={(event) => onSelect(bulb.device_id, event.target.checked)}
          />
          <span>select</span>
        </label>
        <button
          className={`switch${state.power ? ' on' : ''}`}
          role="switch"
          aria-checked={state.power}
          aria-label={state.power ? 'turn off' : 'turn on'}
          onClick={() => void run(() => api.power(bulb.device_id, state.power ? 'off' : 'on'))}
        />
      </header>

      <p className="muted small">
        {bulb.ip} · {bulb.model} · fw {bulb.fw_ver}
        {state.flowing && ' · flowing'}
        {state.delayoff > 0 && ` · off in ${state.delayoff} min`}
      </p>

      <label className="slider">
        <span>
          Brightness <b>{brightness}%</b>
        </span>
        <input
          type="range"
          min={1}
          max={100}
          value={brightness}
          disabled={!state.power}
          onChange={(event) => {
            const value = Number(event.target.value)
            setBrightness(value)
            schedule(() => api.brightness(bulb.device_id, value))
          }}
        />
      </label>

      <div className="tabs" role="tablist">
        <button
          role="tab"
          aria-selected={tab === 'color'}
          className={tab === 'color' ? 'active' : ''}
          onClick={() => setTab('color')}
        >
          Colour
        </button>
        <button
          role="tab"
          aria-selected={tab === 'white'}
          className={tab === 'white' ? 'active' : ''}
          onClick={() => setTab('white')}
        >
          White
        </button>
      </div>

      {tab === 'color' ? (
        <div className="swatches">
          {PRESETS.map((preset) => (
            <button
              key={preset.hex}
              className="swatch"
              style={{ background: preset.hex }}
              title={preset.name}
              aria-label={preset.name}
              disabled={!state.power}
              onClick={() => void run(() => api.color(bulb.device_id, preset.hex))}
            />
          ))}
          <label className="swatch picker" title="pick a colour">
            <input
              type="color"
              value={intToHex(state.rgb)}
              disabled={!state.power}
              onChange={(event) => {
                const hex = event.target.value
                schedule(() => api.color(bulb.device_id, hex))
              }}
            />
          </label>
        </div>
      ) : (
        <label className="slider">
          <span>
            Temperature <b>{kelvin} K</b>
          </span>
          <input
            type="range"
            className="ct"
            style={{ background: ctGradient() }}
            min={CT_MIN}
            max={CT_MAX}
            step={100}
            value={kelvin}
            disabled={!state.power}
            onChange={(event) => {
              const value = Number(event.target.value)
              setKelvin(value)
              schedule(() => api.temperature(bulb.device_id, value))
            }}
          />
        </label>
      )}

      <footer>
        <button
          disabled={!state.power}
          onClick={() =>
            void run(() =>
              state.flowing ? api.stopFlow(bulb.device_id) : api.startFlow(bulb.device_id),
            )
          }
        >
          {state.flowing ? 'Stop flow' : 'Colour flow'}
        </button>
        <select
          value={state.delayoff}
          aria-label="sleep timer"
          onChange={(event) => void run(() => api.timer(bulb.device_id, Number(event.target.value)))}
        >
          {TIMERS.map((timer) => (
            <option key={timer.minutes} value={timer.minutes}>
              {timer.label}
            </option>
          ))}
          {!TIMERS.some((timer) => timer.minutes === state.delayoff) && (
            <option value={state.delayoff}>{state.delayoff} min</option>
          )}
        </select>
        <button
          className="ghost"
          title="keep this state for the next power on"
          onClick={() => void run(() => api.saveDefault(bulb.device_id))}
        >
          Save as default
        </button>
        <button className="ghost" onClick={() => onRemove(bulb.device_id)}>
          Forget
        </button>
      </footer>
    </article>
  )
}
