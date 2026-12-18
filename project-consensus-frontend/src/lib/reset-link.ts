// Older emails carried these parameters in the query string.
export function readResetLink({ hash, search }: Pick<Location, 'hash' | 'search'>) {
  const params = new URLSearchParams(hash.slice(1) || search);
  return { uid: params.get('uid'), token: params.get('token'), sessionId: params.get('sid') };
}
