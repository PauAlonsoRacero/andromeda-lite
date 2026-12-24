export async function commitSetting(change, request = fetch, returnReceipt = false) {
  const {key, value} = change
  const response = await request('/api/security/settings', {
    method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ key, value }),
  })
  if (!response.ok) return false
  const ack = await response.json()
  if (ack.saved !== true || ack.key !== key || ack.value !== value) return false
  return returnReceipt ? ack : true
}
