import type { ActivityEvent, Bulb } from '../api'

interface Props {
  events: ActivityEvent[]
  bulbs: Bulb[]
}

function time(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
}

export function ActivityLog({ events, bulbs }: Props) {
  const names = new Map(bulbs.map((bulb) => [bulb.device_id, bulb.label]))

  return (
    <section className="panel">
      <h2>Activity</h2>
      {events.length === 0 && <p className="muted">Nothing yet.</p>}
      <ul className="events">
        {events.map((event) => (
          <li key={event.id} className={event.ok ? '' : 'failed'}>
            <span className="muted small">{time(event.at)}</span>
            <span className="grow">
              <b>{event.action}</b> {event.detail}
            </span>
            <span className="muted small">{names.get(event.device_id) ?? ''}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}
