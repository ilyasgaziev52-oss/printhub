// Подставка под планшет Samsung Galaxy Tab A9 LTE (SM-X115), без чехла.
// Одна деталь: основание, паз, опора «домиком» с загибом над планшетом и гребёнка для кабелей.
// Планшет заводится верхним краем под загиб и опускается в паз; снимается так же, приподняв.
// Печать на боку, без поддержек.
//
// Оси: X - вправо (если смотреть на экран), Y - назад, Z - вверх. Все размеры в мм.
// Экспорт:  openscad -D 'detal="podstavka"' -o podstavka.stl podstavka_tab_a9.scad
//           openscad -D 'detal="proba"'     -o proba_paza.stl podstavka_tab_a9.scad

/* [Что показать] */
detal = "sborka";           // [sborka:Подставка с планшетом, podstavka:Подставка для печати, proba:Пробный кусок паза]

/* [Планшет] */
planshet_dlina   = 211.0;
planshet_vysota  = 124.7;
planshet_tolsh   = 8.0;     // толщина планшета (с чехлом - толщина в чехле)

/* [Главные размеры] */
zazor            = 0.3;     // паз шире планшета на столько; выбирается по пробе, меньше - плотнее
ugol             = 65;      // угол экрана к столу, градусы
shirina          = 140;     // ширина подставки
glubina          = 110;     // глубина основания
opora_vysota     = 89;      // верх опоры у боков по вертикали над нижним краем планшета, не меньше (к середине она выше)

/* [Толщины] */
osnovanie_tolsh  = 8;       // плита основания
opora_tolsh      = 6.5;     // задняя опора
noga_tolsh       = 5.5;     // косая нога сзади
noga_y           = 86;      // где нога встаёт на основание (от переднего края)
noga_u           = 80;      // где нога подходит к опоре (вдоль экрана от нижнего края)
upor_tolsh       = 5;       // передние упоры
pod_pazom        = 8;       // от стола до самой низкой точки паза

/* [Передние упоры] */
upor_vysota      = 3.8;     // над нижним краем планшета, не больше 4
upor_shirina     = 16;      // участок полной высоты с каждого края
upor_skat        = 16;      // плавный спуск от упора к открытой середине
seredina_uklon   = 36;      // уклон вниз перед экраном в середине, градусы

/* [Загиб над планшетом] */
zagib_nos        = 2;       // полуширина загиба спереди
zagib_skat       = 16.8;    // на этой длине опора плавно переходит в загиб (при печати - не положе 40 градусов)
zagib_sdvig      = 5;       // вершина чуть правее середины, подальше от кнопок
zagib_tolsh      = 4.4;     // передний край загиба
zagib_vyb        = 1.0;     // выборка в опоре под загибом, чтобы планшет мог наклониться
zagib_verh       = 5.4;     // толщина над планшетом
zagib_nahlest    = 1.6;     // заходит на рамку экрана сверху
zagib_podem      = 4.7;     // просвет над планшетом: приподнять и вывести из паза

/* [Скругления] */
r_kromka         = 1.5;     // кромки упора у планшета
r_ugol           = 3;       // внешние углы
r_vnutr          = 9;       // внутренние углы
r_bok            = 2.3;     // боковые торцы (к столу принтера идёт под 45 градусов)

/* [Отверстия в опоре] */
romb_shirina     = 16;      // поперёк (при печати - горизонталь)
romb_dlina       = 22;      // вдоль ширины подставки (при печати - вертикаль), больше ширины
romb_peremychka  = 5;       // между ромбами
romb_kraj        = 7;       // до края опоры

/* [Гребёнка для кабелей] */
gnezda           = [7, 5.6, 4.3, 3.2];  // диаметры гнёзд от входа вглубь
gnezdo_vhod      = 0.8;     // сужение перед каждым гнездом, доля диаметра
zazhim_dlina     = 14;
zazhim_stenka    = 4;

/* [Резиновые ножки] */
nozhka_d         = 10;
nozhka_glub      = 1.5;
nozhka_kraj      = 9.5;     // от центра ножки до края основания

/* [Проба] */
proba_shirina    = 20;
proba_opora      = 35;      // длина куска опоры
proba_zazory     = [0.2, 0.3, 0.5];   // три куска, на них 1, 2 и 3 отверстия

/* [Служебное] */
N = 12;                     // отрезков на скругление
$fn = 48;
eps = 0.01;

// ---------------------------------------------------------------- система координат экрана
// u - вдоль экрана вверх, n - от спинки планшета к экрану; начало - задний нижний угол паза
paz = planshet_tolsh + zazor;
cu = cos(ugol);  su = sin(ugol);
n_per = paz + upor_tolsh;                       // передняя плоскость упоров
// передняя грань идёт параллельно экрану до стола; угол скруглён, и самая передняя точка - ровно Y = 0
y_ug = -r_ugol*(1/tan(ugol/2) - 1);
y0 = y_ug + n_per*su + (pod_pazom + n_per*cu)/tan(ugol);
function W(n, u) = [y0 - n*su + u*cu, pod_pazom + n*cu + u*su];
opora_dlina = opora_vysota/su;                  // длина опоры вдоль экрана

assert(upor_vysota <= 4, "Упор выше 4 мм закроет экран");
assert(romb_dlina >= romb_shirina, "Ромб положе 45 градусов не напечатается без поддержек");
assert(min(osnovanie_tolsh - nozhka_glub, opora_tolsh, noga_tolsh, zagib_tolsh, upor_tolsh, romb_peremychka, zazhim_stenka) >= 4,
       "Стенка тоньше 4 мм");
assert(zagib_podem > upor_vysota + 0.3, "Планшет не выйдет из паза");
assert(dlina(-shirina/2) >= opora_dlina, "Плечи опоры ниже заданной высоты");
assert(W(-opora_tolsh, opora_dlina)[0] < glubina, "Опора выходит за основание");

// ---------------------------------------------------------------- скруглённый многоугольник
function unit(v) = v/norm(v);
function cross2(a, b) = a[0]*b[1] - a[1]*b[0];
// дуга в углу p (между a и b), радиус r; возвращает [точка, внешняя нормаль]
function ugol_duga(a, p, b, r) =
    let (d1 = unit(p - a), d2 = unit(b - p), s = cross2(d1, d2) > 0 ? 1 : -1,
         n1 = [d1[1], -d1[0]], n2 = [d2[1], -d2[0]],
         turn = acos(d1*d2), t = r*tan(turn/2),
         c = p - d1*t - s*r*n1, a1 = atan2(n1[1], n1[0]))
    [for (i = [0:N]) let (f = a1 + s*turn*i/N, nn = [cos(f), sin(f)]) [c + s*r*nn, nn]];
function skrugl(P) = let (k = len(P))
    [for (i = [0:k-1]) each ugol_duga(P[(i+k-1)%k][0], P[i][0], P[(i+1)%k][0], P[i][1])];

// пересечение прямых: точка a вдоль d и точка b вдоль e
function peres(a, d, b, e) = a + d*cross2(b - a, e)/cross2(d, e);
ekr = [cu, su];                                 // направление вверх вдоль экрана
verh = [0, osnovanie_tolsh];
// нога: задняя грань от P до Q, передняя параллельна ей
P = [noga_y, osnovanie_tolsh];
Q = W(-opora_tolsh, noga_u);
dn = unit(Q - P);
P2 = peres(P - noga_tolsh*[dn[1], -dn[0]], dn, verh, [1, 0]);
Q2 = peres(P2, dn, W(-opora_tolsh, 0), ekr);
O2 = peres(W(-opora_tolsh, 0), ekr, verh, [1, 0]);

// наружное сечение при ширине паза p; обход против часовой стрелки в (Y, Z)
function sech(p) = let (sh = [(p - paz)/su, 0], np = p + upor_tolsh) skrugl([
    [[y_ug, 0],                          r_ugol],
    [[glubina, 0],                       2],
    [[glubina, osnovanie_tolsh],         r_ugol],
    [P,                                  6],
    [Q + sh,                             6],
    [W(-opora_tolsh, opora_dlina) + sh,  opora_tolsh/2 - 0.05],
    [W(0, opora_dlina) + sh,             opora_tolsh/2 - 0.05],
    [W(0, 0) + sh,                       0.5],
    [W(p, 0) + sh,                       0.5],
    [W(p, upor_vysota) + sh,             r_kromka],
    [W(np, upor_vysota) + sh,            r_ugol - 0.5]]);
sech_upor = sech(paz);
sech_okno = skrugl([[O2, r_vnutr], [P2, r_vnutr], [Q2, 5]]);      // треугольное окно под ногой

// сечение в открытой середине: те же точки, но вместо упора - пол паза и плавный уклон вниз
r_sk = 4;
n_pol = paz;                                    // пол плоский на всю ширину паза
n_sk = n_pol + r_sk*sin(seredina_uklon);
u_sk = -r_sk*(1 - cos(seredina_uklon));
u_per = u_sk - (n_per - n_sk)*tan(seredina_uklon);
sech_sered = concat(
    [for (i = [0:8*(N+1)-1]) sech_upor[i][0]],
    [for (i = [0:N]) W(n_pol - 0.5 + 0.5*i/N, 0)],
    [for (i = [0:N]) let (f = seredina_uklon*(i+1)/(N+1)) W(n_pol + r_sk*sin(f), -r_sk*(1 - cos(f)))],
    [for (q = ugol_duga(W(n_sk, u_sk), W(n_per, u_per), [y_ug, 0], r_ugol)) q[0]]);

// ---------------------------------------------------------------- верх опоры
M = N + 1;                                      // точек на одно скругление
paz_verh = planshet_vysota + zagib_podem;       // потолок загиба
opora_sered = paz_verh + zagib_verh;            // верх опоры в середине
r_verh = opora_tolsh/2 - 0.05;
nf = [-su, cu];                                 // нормаль к экрану
// цепочка скруглённых углов H между точками a и b
function cep(a, H, b) = let (k = len(H)) [for (i = [0:k-1])
    each ugol_duga(i == 0 ? a : H[i-1][0], H[i][0], i == k-1 ? b : H[i+1][0], H[i][1])];
// верх с загибом в осях экрана [u, n]: опора переходит через планшет и опускается на рамку экрана
niz_nosa = planshet_vysota - zagib_nahlest;
n_nos = paz + zagib_tolsh;
zag = [for (q = cep([0, -opora_tolsh], [
    [[opora_sered, -opora_tolsh], 9],
    [[opora_sered, n_nos],        5],
    [[niz_nosa, n_nos],           2.6],
    [[niz_nosa, paz],             0.7],
    [[paz_verh, paz],             0.7],
    [[paz_verh, -zagib_vyb],      0.7],         // сзади выборка: планшет наклоняется при установке
    [[121, -zagib_vyb],           2],
    [[117.5, 0],                  2]], [0, 0])) q[0]];
// он же без опущенного носа: только козырёк над планшетом
function koz(i) = i >= 2*M && i < 5*M ? [max(zag[i][0], paz_verh), zag[i][1]] : zag[i];
// простой верх высотой L: скруглённая кромка, дальше точки вниз по передней грани
// выборка в передней грани выше 117 мм: плавная, по всей ширине
function vyb(u) = let (v = min(1, max(0, (u - 117)/4))) zagib_vyb*v*v*(3 - 2*v);
function vyb_t(q) = let (p = q[0] - [y0, pod_pazom], u = p*ekr, n = p*nf)
    [q[0] - vyb(u)*min(1, max(0, (n + opora_tolsh)/opora_tolsh))*nf, q[1]];
function verh_prost(L) = [for (q = verh_gladk(L)) vyb_t(q)];
function verh_gladk(L) = let (u0 = L - r_verh - 0.02, u1 = min(u0 - 1, paz_verh + 0.1)) concat(
    cep(W(-opora_tolsh, 0), [[W(-opora_tolsh, L), r_verh], [W(0, L), r_verh]], W(0, 0)),
    [for (i = [1:3*M]) [W(0, u0 + (u1 - u0)*i/(3*M)), nf]],
    [for (i = [1:3*M]) [W(0, u1 - 15*i/(3*M)), nf]]);
// силуэт опоры: площадка у загиба, крутой склон (чтобы за кнопками было свободно) и пологие плечи
ploshadka = 15;  sk_verh = 8;  sk_dlina = 20;  sk_niz = 16;  ukl = 1.1;  ukl_plech = 0.25;
function spad(v) = v <= 0 ? 0 : v < sk_verh ? ukl*v*v/(2*sk_verh)
    : v < sk_dlina ? ukl*(v - sk_verh/2)
    : let (q = min(v - sk_dlina, sk_niz), o = max(0, v - sk_dlina - sk_niz))
      ukl*(sk_dlina - sk_verh/2) + ukl*q - (ukl - ukl_plech)*q*q/(2*sk_niz) + ukl_plech*o;
function dlina(x) = opora_sered - spad(abs(x - zagib_sdvig) - ploshadka);
// доля козырька и доля опущенного носа: сначала растёт вперёд, потом вниз; в конце закругляется
function glub(x) = zagib_nos + zagib_skat - abs(x - zagib_sdvig);
function dol(v, l, z) = v <= 0 ? 0 : v >= l ? 1 : let (s = l - z/2) v < l - z ? v/s : 1 - (l-v)*(l-v)/(2*z*s);
// кольцо на расстоянии x: низ, верх, паз с упором; d - сжатие у торцов
function smes(a, b, q) = [for (i = [0:len(a)-1]) a[i]*(1-q) + b[i]*q];
function koltso(x, d) = let (v = verh_prost(dlina(x)), g = glub(x), a = dol(g, 11.5, 3), b = dol(g - 10.9, zagib_skat - 10.9, 1.5), u = dolya(x)) concat(
    [for (i = [0:5*M-1]) sech_upor[i][0] - d*sech_upor[i][1]],
    a == 0 ? [for (q = v) q[0] - d*q[1]]
           : [for (i = [0:8*M-1]) let (z = koz(i)*(1-b) + zag[i]*b) v[i][0]*(1-a) + W(z[1], z[0])*a],
    u == 0 ? [for (i = [7*M:11*M-1]) sech_upor[i][0] - d*sech_upor[i][1]]
           : [for (i = [7*M:11*M-1]) sech_upor[i][0]*(1-u) + sech_sered[i]*u]);

// тело по кольцам: K = [[x, [[y,z],...]], ...], x растёт
module obolochka(K) {
    m = len(K[0][1]);  k = len(K);
    polyhedron(
        points = [for (q = K) for (p = q[1]) [q[0], p[0], p[1]]],
        faces = concat(
            [[for (i = [0:m-1]) i]],
            [[for (i = [m-1:-1:0]) (k-1)*m + i]],
            [for (j = [0:k-2]) for (i = [0:m-1]) let (a = j*m+i, b = j*m+(i+1)%m) [a, a+m, b+m]],
            [for (j = [0:k-2]) for (i = [0:m-1]) let (a = j*m+i, b = j*m+(i+1)%m) [a, b+m, b]]),
        convexity = 10);
}

// ---------------------------------------------------------------- тело подставки
// торец: [отступ от торца, сжатие сечения] - дуга 45 градусов и фаска 45 градусов
torec = concat([[0, r_bok*(2 - sqrt(2))]],
               [for (i = [0:4]) let (f = 45*(1 - i/4)) [r_bok*(1 - sin(f)), r_bok*(1 - cos(f))]]);
function dolya(x) = let (v = (shirina/2 - abs(x) - upor_shirina)/upor_skat) v <= 0 ? 0 : v >= 1 ? 1 : (1 - cos(180*v))/2;
// кольца нужны только там, где меняется форма: спуск упора и вершина опоры
// кольца нужны только там, где меняется форма
kraj = [for (q = torec) let (x = -shirina/2 + q[0]) [x, koltso(x, q[1])]];
zl = -zagib_nos - zagib_skat + zagib_sdvig;  zp = zagib_nos + zagib_skat + zagib_sdvig;
xsk = concat([for (i = [0:12]) -shirina/2 + upor_shirina + upor_skat*i/12],
             [for (x = [-36 : 2 : zl - 0.5]) x], [for (i = [0:21]) zl + zagib_skat*i/21],
             [for (i = [0:21]) zp - zagib_skat*(1 - i/21)], [for (x = [zp + 1 : 2 : 37]) x],
             [for (i = [12:-1:0]) shirina/2 - upor_shirina - upor_skat*i/12]);
bok = shirina/2 - r_bok;  x_up = shirina/2 - upor_shirina;
xk = concat([for (i = [1:5]) -bok + (bok - x_up)*i/6], xsk, [for (i = [5:-1:1]) bok - (bok - x_up)*i/6]);
kolca = concat(kraj, [for (x = xk) [x, koltso(x, 0)]],
               [for (i = [len(torec)-1:-1:0]) let (x = shirina/2 - torec[i][0]) [x, koltso(x, torec[i][1])]]);
function kol_o(d) = [for (q = sech_okno) q[0] + d*q[1]];
module telo() {
    difference() {
        obolochka(kolca);
        // окно: кромки на торцах скруглены так же
        pr = concat([[-1, torec[0][1]]], torec);  m = len(pr);
        obolochka(concat([for (q = pr) [-shirina/2 + q[0], kol_o(q[1])]],
                         [for (i = [m-1:-1:0]) [shirina/2 - pr[i][0], kol_o(pr[i][1])]]));
    }
}

// перенос из (X вдоль ширины, u, n) в мировые координаты
module na_ekran() multmatrix([[1, 0, 0, 0],
                              [0, cu, -su, y0],
                              [0, su,  cu, pod_pazom],
                              [0, 0, 0, 1]]) children();

// ---------------------------------------------------------------- ромбы
// ромб в плоскости (X, u), острым углом вдоль X; кромки с обеих сторон скруглены
module romb(noga = false) {
    a = romb_dlina/2;  b = romb_shirina/2;  r = 1;
    s = skrugl([[[-a, 0], 1.5], [[0, -b], 1.5], [[a, 0], 1.5], [[0, b], 1.5]]);
    // [от какой грани (1 - задняя), отступ от неё, расширение]
    pr = concat([[1, -3, r]],
                [for (i = [0:3]) [1, r*(1 - cos(30*i)), r*(1 - sin(30*i))]],
                [for (i = [3:-1:0]) [0, -r*(1 - cos(30*i)), r*(1 - sin(30*i))]],
                [[0, 1, r]]);
    m = len(s);  k = len(pr);
    polyhedron(
        points = [for (q = pr) for (p = s) let (v = p[0] + q[2]*p[1])
                  [v[0], v[1], q[1] - q[0]*opora_tolsh]],
        faces = concat(
            [[for (i = [0:m-1]) i]], [[for (i = [m-1:-1:0]) (k-1)*m + i]],
            [for (j = [0:k-2]) for (i = [0:m-1]) let (a = j*m+i, b = j*m+(i+1)%m) [a, a+m, b+m]],
            [for (j = [0:k-2]) for (i = [0:m-1]) let (a = j*m+i, b = j*m+(i+1)%m) [a, b+m, b]]),
        convexity = 4);
}
module romby() {
    a = romb_dlina/2;  b = romb_shirina/2;
    k = 1 + romb_peremychka/2*sqrt(a*a + b*b)/(a*b);      // шаг сетки с нужной перемычкой
    A = a*k;  B = b*k;
    kol = ceil(shirina/2/A);
    // ромб целиком внутри опоры, не задевает углы окна и место, где подходит нога
    function verh_u(x) = dlina(x);
    function vlezet(x, u) = abs(x) + a <= shirina/2 - romb_kraj
        && u + b + romb_kraj <= verh_u(x) && u + romb_kraj + 1 <= min(verh_u(x - a), verh_u(x + a))
        && u + b <= planshet_vysota - 7
        && u - b >= 13 && (u + b <= noga_u - 14 || u - b >= noga_u + 7);
    for (m = [0:12]) for (i = [-kol:kol])
        if ((m + i + 2*kol) % 2 == 0 && vlezet(i*A, 21.5 + m*B))
            na_ekran() translate([i*A, 21.5 + m*B, 0]) romb();
}
// такие же ромбы в ноге: воздух из-под опоры уходит назад
module romby_nogi() {
    a = romb_dlina/2;  b = romb_shirina/2;
    k = 1 + romb_peremychka/2*sqrt(a*a + b*b)/(a*b);
    A = a*k;  B = b*k;
    L = norm(Q - P);
    c = (P + P2)/2;                             // низ ноги по оси
    ang = atan2(dn[1], dn[0]);
    for (m = [-1:1]) for (i = [-3:3]) if ((m + i + 4) % 2 == 1)
        translate([0, c[0], c[1]]) rotate([ang, 0, 0])
            translate([i*A, L*0.47 + m*B, 0]) translate([0, 0, opora_tolsh/2]) romb(true);
}

// ---------------------------------------------------------------- гребёнка для кабелей
// ряд гнёзд от большого к малому, вход справа: кабель вдавливается до своего гнезда
function summa(v, k) = k < 0 ? 0 : v[k] + summa(v, k - 1);
module zazhim() {
    r0 = gnezda[0]/2;
    h = 2*r0 + zazhim_stenka;                   // высота над основанием
    xr = shirina/2 - r_bok;                     // правый торец
    k = len(gnezda);
    // центры: соседние окружности пересекаются по сужению
    function pol(d, w) = sqrt(d*d - w*w)/2;     // от центра до хорды шириной w
    function centr(i) = i == 0 ? xr - 2.2 - pol(gnezda[0], gnezda[0]*gnezdo_vhod)
        : let (w = gnezda[i]*gnezdo_vhod) centr(i-1) - pol(gnezda[i-1], w) - 0.6 - pol(gnezda[i], w);
    xw = centr(k-1) - gnezda[k-1]/2 - zazhim_stenka;
    module telo_z(d) offset(r = 3.5 - d) offset(delta = -3.5)
        polygon([[xw - h - 4, -4], [xr, -4], [xr, h], [xw, h]]);
    rk = 2;                                     // скругление торцов
    translate([0, glubina - r_ugol - 1, osnovanie_tolsh]) rotate([90, 0, 0]) difference() {
        hull() for (i = [0:5], v = [0, 1]) let (f = 90*i/5, e = rk*(1 - sin(f)), d = rk*(1 - cos(f)))
            translate([0, 0, v == 0 ? e : zazhim_dlina - e - 0.01]) linear_extrude(0.01) telo_z(d);
        translate([0, 0, -1]) linear_extrude(zazhim_dlina + 2) translate([0, r0]) offset(r = -0.3) offset(delta = 0.3) {
            for (i = [0:k-1]) translate([centr(i), 0]) circle(d = gnezda[i]);
            for (i = [1:k-1]) let (w = gnezda[i]*gnezdo_vhod)
                translate([(centr(i) + centr(i-1))/2, 0]) square([(centr(i-1) - centr(i)), w], center = true);
            w = gnezda[0]*gnezdo_vhod;
            polygon([[centr(0), -w/2], [xr - 1.8, -w/2], [xr + 1, -w/2 - 2.2], [xr + 1, w/2 + 2.2], [xr - 1.8, w/2], [centr(0), w/2]]);
        }
    }
}

// ---------------------------------------------------------------- сборка детали
module nozhki() for (sx = [-1, 1], y = [nozhka_kraj, glubina - nozhka_kraj])
    translate([sx*(shirina/2 - nozhka_kraj), y, -1]) cylinder(d = nozhka_d, h = nozhka_glub + 1);

module podstavka() difference() {
    union() { telo(); zazhim(); }
    romby();
    romby_nogi();
    nozhki();
}

// три куска паза с разным зазором: то же сечение, обрезанное по основанию и опоре
module kusok(p, metok) rotate([90, 0, 90]) linear_extrude(proba_shirina) difference() {
    offset(r = 1) offset(delta = -1) intersection() {
        difference() { polygon([for (q = sech(p)) q[0]]);  polygon([for (q = sech_okno) q[0]]); }
        polygon([[-1, -1], [O2[0] + 8, -1], W(-opora_tolsh - 6, 6),
                 W(-opora_tolsh - 6, proba_opora), W(paz + 40, proba_opora)]);
    }
    for (i = [1:metok]) translate(W(-opora_tolsh/2, proba_opora - 1 - 5*i)) rotate(45) circle(d = 2, $fn = 4);
}
module proba() for (i = [0:len(proba_zazory)-1])
    translate([0, 48*i, 0]) na_bok() kusok(planshet_tolsh + proba_zazory[i], i + 1);

module planshet() na_ekran() color("DimGray") translate([-planshet_dlina/2, 0, 0])
    cube([planshet_dlina, planshet_vysota, planshet_tolsh]);

module na_bok() rotate([0, -90, 0]) children();          // левым боком на стол принтера

if (detal == "podstavka")   translate([0, 0, shirina/2]) na_bok() podstavka();
else if (detal == "proba")  proba();
else if (detal == "obolochka") obolochka(kolca);         // только оболочка: быстро, для подбора
else if (detal == "telo")   podstavka();                 // в рабочем положении, для проверки
else { podstavka(); %planshet(); }
