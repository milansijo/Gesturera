const API_URL = import.meta.env.VITE_API_URL;

// FastAPI sends `detail` as a string, or as an array of {msg, loc} for validation errors
function errorText(data, status) {
  const detail = data?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const text = detail.filter(d => d?.msg).map(d => {
      if (d.msg.startsWith('Value error, ')) return d.msg.slice('Value error, '.length);
      const field = Array.isArray(d.loc) ? d.loc.at(-1) : null;
      return typeof field === 'string' && field !== 'body' ? `${field[0].toUpperCase()}${field.slice(1)}: ${d.msg}` : d.msg;
    }).join('. ');
    if (text) return text;
  }
  return `Something went wrong on the server (error ${status}). Please try again.`;
}

/**
 * Calls the API with the stored token and returns the parsed JSON.
 * Throws an Error with a readable message and a `status` (0 = the server was not reached).
 */
export async function api(path, options = {}) {
  const token = localStorage.getItem('token');
  let res;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...options,
      headers: { ...(token && { Authorization: `Bearer ${token}` }), ...options.headers },
    });
  } catch {
    throw Object.assign(new Error("Can't reach the server. Check your connection and try again."), { status: 0 });
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw Object.assign(new Error(errorText(data, res.status)), { status: res.status });
  return data;
}
