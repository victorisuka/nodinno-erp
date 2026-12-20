import QRCode from 'qrcode'
import { useEffect, useState } from 'react'

/** QR code dessiné dans le navigateur : la clé secrète ne part vers aucun service extérieur. */
export function QrCode({ value, label }: { value: string; label: string }) {
  const [svg, setSvg] = useState('')
  useEffect(() => {
    let alive = true
    void QRCode.toString(value, { type: 'svg', margin: 1, errorCorrectionLevel: 'M' }).then(
      (markup) => alive && setSvg(markup),
    )
    return () => {
      alive = false
    }
  }, [value])
  if (!svg) return null
  return (
    <img
      src={`data:image/svg+xml;utf8,${encodeURIComponent(svg)}`}
      alt={label}
      width={200}
      height={200}
      className="rounded border border-neutral-300 bg-white p-2"
    />
  )
}
