import React from 'react';
import { X } from 'lucide-react';
import { StatusBadge } from '../components/ui';

export function Page({ children }: { children: React.ReactNode }) {
  return <div className="page">{children}</div>;
}

export function PageHeader({ eyebrow, title, subtitle, right }: { eyebrow: string; title: string; subtitle: string; right?: React.ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </div>
      {right}
    </header>
  );
}

export function Drawer({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" onClick={(event) => event.stopPropagation()}>
        <div className="drawer-header">
          <div>
            <div className="eyebrow">Detail View</div>
            <h2>{title}</h2>
          </div>
          <button className="icon-button" type="button" onClick={onClose} aria-label="Close detail panel"><X size={16} /></button>
        </div>
        {children}
      </aside>
    </div>
  );
}

export function Info({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="info-box">
      <div className="info-label">{label}</div>
      <div className="info-value">{value}</div>
    </div>
  );
}

export function Select({ label, value, options, onChange, disabled }: { label: string; value: string; options: { label: string; value: string }[]; onChange: (val: string) => void; disabled?: boolean }) {
  return (
    <label className="field">
      <span>{label}</span>
      <select value={value} disabled={disabled} onChange={(event) => onChange(event.target.value)}>
        {options.map((opt) => (
          <option key={opt.value} value={opt.value}>{opt.label}</option>
        ))}
      </select>
    </label>
  );
}

export function ProcessStep({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="process-step">
      <div className="process-step-title">{title}</div>
      <div className="process-step-detail">{detail}</div>
    </div>
  );
}

export function SummaryRow({ label, value, detail, title, detailTone }: {
  label: string;
  value: React.ReactNode;
  detail: string;
  title?: string;
  /** Colours the detail as an improvement (positive) or a worse result (negative). */
  detailTone?: 'positive' | 'negative' | 'neutral';
}) {
  return (
    <div className="summary-row" title={title}>
      <div>
        <label>{label}</label>
        <p className={detailTone ? `change-${detailTone}` : undefined} data-tone={detailTone}>{detail}</p>
      </div>
      <strong>{value}</strong>
    </div>
  );
}

export function StatusTag({ status }: { status: string }) {
  return <StatusBadge status={status} />;
}
