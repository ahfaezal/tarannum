const MALAYSIA_TIME_ZONE = "Asia/Kuala_Lumpur";

// Recording and activity timestamps from the API are UTC, sometimes without
// an explicit zone suffix. Preserve offsets when the API does provide one.
export const parseUtcTimestamp = (value: string): Date => {
  const normalized = value.trim().replace(" ", "T");
  const hasTime = /^\d{4}-\d{2}-\d{2}T/.test(normalized);
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(normalized);
  return new Date(hasTime && !hasZone ? `${normalized}Z` : normalized);
};

export const formatMalaysiaDateTime = (
  value: string,
  options: Intl.DateTimeFormatOptions = {},
): string => {
  const date = parseUtcTimestamp(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("ms-MY", {
    ...options,
    timeZone: MALAYSIA_TIME_ZONE,
  }).format(date);
};

export const malaysiaYearMonth = (value: string): string => {
  const date = parseUtcTimestamp(value);
  if (Number.isNaN(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    timeZone: MALAYSIA_TIME_ZONE,
  }).formatToParts(date);
  const year = parts.find((part) => part.type === "year")?.value;
  const month = parts.find((part) => part.type === "month")?.value;
  return `${year}-${month}`;
};
