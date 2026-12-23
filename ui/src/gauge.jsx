import { VStack } from '@astryxdesign/core/Stack';
import { Text } from '@astryxdesign/core/Text';

const R = 46;
const AROUND = 2 * Math.PI * R;
const ARC = AROUND * 0.75;

/* A dial from empty to full. Cobalt while there is room, red above 90%. */
export function Gauge({ label, ratio, value, detail }) {
  const part = Math.max(0, Math.min(ratio || 0, 1));
  const ring = { cx: 56, cy: 56, r: R, fill: 'none', strokeWidth: 10, transform: 'rotate(135 56 56)' };
  return (
    <VStack align="center" gap={1}>
      <svg width="112" height="112" viewBox="0 0 112 112" role="img" aria-label={`${label}: ${value} ${detail}`}>
        <circle {...ring} stroke="var(--color-border)" strokeDasharray={`${ARC} ${AROUND}`} />
        {part > 0 && <circle {...ring} stroke={part > 0.9 ? 'var(--color-error)' : 'var(--color-accent)'} strokeDasharray={`${ARC * part} ${AROUND}`} />}
        <text x="56" y="61" textAnchor="middle" fill="var(--color-text-primary)" fontSize="15" fontFamily="IBM Plex Mono, monospace">{value}</text>
      </svg>
      <Text weight="semibold">{label}</Text>
      <Text type="supporting">{detail}</Text>
    </VStack>
  );
}
