import base64

with open('frontend/assets/logo_256.png', 'rb') as f:
    img_b64 = base64.b64encode(f.read()).decode()

html = r'''<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{background:#111;display:flex;justify-content:center;align-items:center;min-height:100vh;font-family:Arial,sans-serif}
.overlay{width:360px;height:400px;background:rgba(0,0,0,0.85);border-radius:24px;display:flex;flex-direction:column;justify-content:center;align-items:center;gap:25px}
canvas{width:180px;height:180px}
.spinner-text{color:#888;font-size:20px;font-weight:600;letter-spacing:0.3px}
</style>
</head>
<body>
<div class="overlay">
<canvas id="c" width="300" height="300"></canvas>
<div class="spinner-text">Carregando<span id="dots"></span></div>
</div>
<script>
var img=new Image();
img.onload=function(){
var c=document.getElementById("c");
var cx=c.getContext("2d");
var W=360,S=240,ST=24;

function mkLogo(inv){
var t=document.createElement("canvas");
t.width=S;t.height=S;
var tc=t.getContext("2d");
tc.drawImage(img,0,0,S,S);
var d=tc.getImageData(0,0,S,S);
for(var y=0;y<S;y++){
var keep=inv?(Math.floor(y/ST)%2===1):(Math.floor(y/ST)%2===0);
if(!keep){for(var x=0;x<S;x++){d.data[(y*S+x)*4+3]=0}}
}
tc.putImageData(d,0,0);
return t
}

var L1=mkLogo(false);
var L2=mkLogo(true);

function r(t){
cx.clearRect(0,0,W,W);
var p=(t/1000)%2.5/2.5;
var o,rot;
if(p<0.1){o=0;rot=0}
else if(p<0.35){var q=(p-0.1)/0.25;o=q*60;rot=0}
else if(p<0.66){var q=(p-0.35)/0.31;o=60;rot=q*Math.PI*2}
else if(p<0.9){var q=(p-0.66)/0.24;o=(1-q)*60;rot=Math.PI*2}
else{o=0;rot=Math.PI*2}
cx.save();cx.translate(W/2-o,W/2);cx.rotate(rot);cx.drawImage(L1,-S/2,-S/2,S,S);cx.restore();
cx.save();cx.translate(W/2+o,W/2);cx.rotate(rot);cx.drawImage(L2,-S/2,-S/2,S,S);cx.restore();
requestAnimationFrame(r)
}
requestAnimationFrame(r);
};
img.src="data:image/png;base64,IMG_BASE64";

var dotEl=document.getElementById("dots");
var dotCount=0;
setInterval(function(){
dotCount=(dotCount+1)%4;
dotEl.textContent=".".repeat(dotCount);
},500);
</script>
</body>
</html>
'''

html = html.replace('IMG_BASE64', img_b64)

with open('C:/Users/Christopher/Documents/Projetos/ECOnnect/loading_preview.html', 'w') as f:
    f.write(html)

print('OK - ' + str(len(html)) + ' bytes')
