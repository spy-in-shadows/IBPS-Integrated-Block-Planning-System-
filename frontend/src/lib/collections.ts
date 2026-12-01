import React from 'react';

export function setFilter(setFilters: React.Dispatch<React.SetStateAction<Record<string, string>>>, key: string, value: string) {
  setFilters((prev) => {
    const next = { ...prev };
    if (value) next[key] = value;
    else delete next[key];
    return next;
  });
}

export function groupBy<T>(items: T[], getKey: (item: T) => string) {
  return items.reduce<Record<string, T[]>>((acc, item) => {
    const key = getKey(item);
    acc[key] = [...(acc[key] ?? []), item];
    return acc;
  }, {});
}

export function unique<T>(items: T[]) {
  return [...new Set(items)].filter(Boolean);
}
