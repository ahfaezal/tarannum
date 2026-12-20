// The API stores UTC timestamps but may omit the UTC suffix when serializing them.
export function parseChallengeTime(value: string): Date {
  const hasTimezone = /(?:z|[+-]\d{2}:?\d{2})$/i.test(value);
  return new Date(hasTimezone ? value : `${value}Z`);
}
