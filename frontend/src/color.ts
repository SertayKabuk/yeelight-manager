/** Colour helpers for previews: what the bulb is emitting, roughly. */

export const CT_MIN = 1700
export const CT_MAX = 6500

/** Approximate a black-body temperature as sRGB (Tanner Helland's fit). */
export function kelvinToHex(kelvin: number): string {
  const t = Math.max(1000, Math.min(40000, kelvin)) / 100
  let r: number
  let g: number
  let b: number

  if (t <= 66) {
    r = 255
    g = 99.4708025861 * Math.log(t) - 161.1195681661
    b = t <= 19 ? 0 : 138.5177312231 * Math.log(t - 10) - 305.0447927307
  } else {
    r = 329.698727446 * Math.pow(t - 60, -0.1332047592)
    g = 288.1221695283 * Math.pow(t - 60, -0.0755148492)
    b = 255
  }
  return rgbToHex(clamp(r), clamp(g), clamp(b))
}

function clamp(value: number): number {
  return Math.round(Math.max(0, Math.min(255, value)))
}

function rgbToHex(r: number, g: number, b: number): string {
  return `#${((r << 16) | (g << 8) | b).toString(16).padStart(6, '0')}`
}

export function intToHex(rgb: number): string {
  return `#${(rgb & 0xffffff).toString(16).padStart(6, '0')}`
}

/** The colour a bulb is showing, dimmed by its brightness when it is off. */
export function bulbColor(mode: number, rgb: number, ct: number): string {
  return mode === 2 ? kelvinToHex(ct) : intToHex(rgb)
}

/** A CSS gradient spanning the bulb's colour-temperature range. */
export function ctGradient(): string {
  const stops = [1700, 2500, 3400, 4300, 5200, 6500].map(
    (k) => `${kelvinToHex(k)} ${((k - CT_MIN) / (CT_MAX - CT_MIN)) * 100}%`,
  )
  return `linear-gradient(90deg, ${stops.join(', ')})`
}

export const PRESETS = [
  { name: 'Red', hex: '#ff0000' },
  { name: 'Orange', hex: '#ff7f00' },
  { name: 'Amber', hex: '#ffd8a0' },
  { name: 'Green', hex: '#00ff00' },
  { name: 'Teal', hex: '#00ffd5' },
  { name: 'Blue', hex: '#0066ff' },
  { name: 'Violet', hex: '#8000ff' },
  { name: 'Pink', hex: '#ff69b4' },
]
