export function menuNext(labels, index, key) {
  if (!labels.length) return -1
  if (key==='Home') return 0
  if (key==='End') return labels.length-1
  if (key==='ArrowDown') return (index+1)%labels.length
  if (key==='ArrowUp') return index<=0 ? labels.length-1 : index-1
  if (key.length===1 && key!==' ') {
    for(let i=1;i<=labels.length;i++) {
      const n=(index+i)%labels.length
      if(labels[n].trim().toLocaleLowerCase().startsWith(key.toLocaleLowerCase()))return n
    }
  }
  return -1
}
