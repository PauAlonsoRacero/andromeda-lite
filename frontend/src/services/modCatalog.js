// Display only entries whose local detail can actually be opened.
function select(list, type, ids) {
  const index = new Map(list.map(x => [x.id,x]))
  return [...new Set([...ids,...index.keys()])].filter(id => index.has(id)).map(id => {
    const item = index.get(id)
    return {...item, name:item.name || item.label || id, modType:type}
  })
}

export function modCatalog(plugins, skills, servers, overview, labels, match) {
  const packages = select(plugins,'plugin',['documentos','datos','desarrollo-web','diseno'])
  const tasks = select(skills,'skill',['crear-pptx','crear-docx','crear-xlsx','code-review','api-design'])
  const connectors = select(servers,'connector',['git'])
  const featured = Array.from({length:Math.max(packages.length,tasks.length,connectors.length)},(_,i) =>
      [packages[i],tasks[i],connectors[i]]).flat().filter(x => x && match(x))
  const counts = new Map()
  for (const {category} of plugins) if (category) counts.set(category,(counts.get(category)||0)+1)
  const categories = [...counts].map(([slug,count]) => ({slug,count,label:labels[slug] || slug}))
    .filter(match).sort((a,b) => b.count-a.count)
  const recent = overview.new?.length
    ? overview.new.map(x => tasks.find(task => task.id===x.id)).filter(x => x && match(x))
    : tasks.slice().reverse().filter(match)
  const flows = [
    ...(overview.workflows || []).map(w => ({...w,modType:'workflow'})),
    ...tasks.filter(x => !x.user_created).map(x => ({...x,modType:'proposal'}))
  ].filter(match)
  return {categories, flows:flows.slice(0,Math.max(8,overview.workflows?.length || 0)), recent:recent.slice(0,8),
    featured:featured.slice(0,12), mine:featured.filter(x => x.modType==='skill' ? x.user_created : x.enabled)}
}
