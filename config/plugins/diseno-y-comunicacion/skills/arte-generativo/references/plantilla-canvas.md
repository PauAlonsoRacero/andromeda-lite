# Plantilla de página (canvas con semilla)

Estructura de la página (tipo «page», libs ["andromeda-page"]):

```html
<main class="pieza">
  <aside>
    <h1>Nombre de la pieza</h1>
    <p>Semilla: <output id="semilla">1</output></p>
    <button id="ant">Anterior</button> <button id="sig">Siguiente</button> <button id="azar">Aleatoria</button>
    <label>Densidad <input id="p-densidad" type="range" min="10" max="400" value="120"></label>
    <!-- un input por parámetro -->
    <button id="bajar">Descargar PNG</button>
  </aside>
  <canvas id="lienzo" width="900" height="900"></canvas>
</main>
<script>
// Generador con semilla (mulberry32): misma semilla → misma secuencia
function generador(s){return function(){s|=0;s=s+0x6D2B79F5|0;var t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}
// Ruido de valor 2D suavizado (sin librerías)
function crearRuido(azar){var p=[];for(var i=0;i<256;i++)p.push(azar());
  function v(x,y){return p[(x*73856093^y*19349663)&255]}
  function s(t){return t*t*(3-2*t)}
  return function(x,y){var xi=Math.floor(x),yi=Math.floor(y),xf=x-xi,yf=y-yi;
    var a=v(xi,yi),b=v(xi+1,yi),c=v(xi,yi+1),d=v(xi+1,yi+1);
    return a+(b-a)*s(xf)+(c-a)*s(yf)+(a-b-c+d)*s(xf)*s(yf)}}
var semilla=1, lienzo=document.getElementById('lienzo'), ctx=lienzo.getContext('2d');
function param(id){return Number(document.getElementById('p-'+id).value)}
function dibujar(){var azar=generador(semilla), ruido=crearRuido(azar);
  document.getElementById('semilla').textContent=semilla;
  ctx.fillStyle='#f3efe6';ctx.fillRect(0,0,lienzo.width,lienzo.height);
  // … algoritmo de la pieza: usa solo azar() y ruido(x,y)
}
document.getElementById('ant').addEventListener('click',function(){semilla=Math.max(1,semilla-1);dibujar()});
document.getElementById('sig').addEventListener('click',function(){semilla+=1;dibujar()});
document.getElementById('azar').addEventListener('click',function(){semilla=1+Math.floor(Math.random()*99999);dibujar()});
document.querySelectorAll('input[type=range]').forEach(function(e){e.addEventListener('input',dibujar)});
document.getElementById('bajar').addEventListener('click',function(){Andromeda.download('pieza-semilla-'+semilla+'.txt',lienzo.toDataURL('image/png'))});
dibujar();
</script>
```

Notas:
- Escribe texto con textContent, nunca con innerHTML (el validador lo rechaza).
- Nada de fetch, almacenamiento, Workers ni scripts externos.
- Math.random solo para elegir una semilla nueva; el dibujo usa azar().
- La descarga entrega el PNG como data URL en texto; dilo a la persona si prefiere exportar el artefacto.
