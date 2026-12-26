// Подставка под планшет Samsung Galaxy Tab A9 LTE (SM-X115), без чехла.
// Одна деталь: основание, паз, опора «домиком», верхний зацеп и гребёнка для кабелей.
// Отдельно печатается клин: он вставляется над планшетом под зацеп и убирает весь люфт.
// Печать на боку, без поддержек.
//
// Оси: X - вправо (если смотреть на экран), Y - назад, Z - вверх. Все размеры в мм.
// Экспорт:  openscad -D 'detal="podstavka"' -o podstavka.stl podstavka_tab_a9.scad
//           openscad -D 'detal="klin"'      -o klin.stl podstavka_tab_a9.scad
//           openscad -D 'detal="proba"'     -o proba_paza.stl podstavka_tab_a9.scad

/* [Что показать] */
detal = "sborka";           // [sborka:Подставка с планшетом, podstavka:Подставка для печати, klin:Клин, proba:Пробный кусок паза]

/* [Планшет] */
planshet_dlina   = 211.0;
planshet_vysota  = 124.7;
planshet_tolsh   = 8.0;     // толщина планшета (с чехлом - толщина в чехле)

/* [Главные размеры] */
zazor            = 0.3;     // паз шире планшета на столько; выбирается по пробе, меньше - плотнее
ugol             = 65;      // угол экрана к столу, градусы
shirina          = 140;     // ширина подставки
glubina          = 110;     // глубина основания
opora_vysota     = 89;      // верх опоры у боков, по вертикали над нижним краем планшета (к середине она выше)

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

/* [Верхний зацеп и клин] */
zacep_shir       = 17;      // полуширина у опоры; кнопки планшета кончаются в 17,5 мм слева от середины
zacep_nos        = 5;       // полуширина спереди
zacep_sdvig      = 4;       // зацеп сдвинут вправо, подальше от кнопок
zacep_tolsh      = 4.4;
zacep_nahlest    = 1.6;     // заходит на рамку экрана сверху
zacep_podem      = 4.6;     // просвет над планшетом: приподнять и вывести из паза
klin_ugol        = 4;       // уклон клина, градусы: сам не выскакивает
klin_dlina       = 46;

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
assert(min(osnovanie_tolsh - nozhka_glub, opora_tolsh, noga_tolsh, zacep_tolsh, upor_tolsh, romb_peremychka, zazhim_stenka) >= 4,
       "Стенка тоньше 4 мм");
assert(zacep_podem > upor_vysota + 0.5, "Планшет не выйдет из паза");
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

function koltso(d) = [for (q = sech_upor) q[0] - d*q[1]];         // сечение, сжатое на d
function smes(t) = [for (i = [0:len(sech_upor)-1]) sech_upor[i][0]*(1-t) + sech_sered[i]*t];

// опора к середине поднимается до зацепа ровным скатом: подъём верха на расстоянии x от середины
paz_verh = planshet_vysota + zacep_podem;       // потолок зацепа у его левого края
opora_sered = paz_verh + (2*zacep_shir + 4)*tan(klin_ugol) + zacep_tolsh;
skat_r = 9;                                     // скругление перехода к плоскому верху
function podem(x) = let (v = abs(x) - zacep_shir, l = shirina/2 - zacep_shir - skat_r/2)
    (opora_sered - opora_dlina)*(1 - (v <= 0 ? 0 : v < skat_r ? v*v/(2*skat_r) : v - skat_r/2)/l);
function podnyat(S, h) = [for (i = [0:len(S)-1]) (i >= 5*(N+1) && i < 7*(N+1)) ? S[i] + h*ekr : S[i]];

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
function dolya(x) = let (v = (x + shirina/2 - upor_shirina)/upor_skat) v <= 0 ? 0 : v >= 1 ? 1 : (1 - cos(180*v))/2;
// кольца нужны только там, где меняется форма: спуск упора и вершина опоры
xk = concat([for (i = [0:12]) -shirina/2 + upor_shirina + upor_skat*i/12],
            [for (i = [0:8]) -zacep_shir - skat_r*(1 - i/8)]);
levaya = concat(
    [for (q = torec) let (x = -shirina/2 + q[0]) [x, podnyat(koltso(q[1]), podem(x))]],
    [for (x = xk) [x, podnyat(smes(dolya(x)), podem(x))]]);
function kol_o(d) = [for (q = sech_okno) q[0] + d*q[1]];
module telo() {
    k = len(levaya);
    difference() {
        obolochka(concat(levaya, [for (i = [k-1:-1:0]) [-levaya[i][0], levaya[i][1]]]));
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
    function verh_u(x) = opora_dlina + podem(x);
    function vlezet(x, u) = abs(x) + a <= shirina/2 - romb_kraj
        && u + b + romb_kraj <= verh_u(abs(x)) && u + romb_kraj <= verh_u(abs(x) + a)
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

// ---------------------------------------------------------------- верхний зацеп
// потолок поднимается вправо под углом клина; бока сходятся вперёд, чтобы печатался без поддержек
module zacep() na_ekran() translate([zacep_sdvig, 0, 0]) {
    n1 = paz + zacep_tolsh;
    niz = planshet_vysota - zacep_nahlest;
    xl = -zacep_nos - zacep_tolsh;              // здесь ската хватает до передней стенки зацепа
    intersection() {
        translate([-zacep_shir - 1, 0, 0]) rotate([90, 0, 90]) linear_extrude(2*zacep_shir + 6)
            offset(r = -1) offset(delta = 1) offset(r = 1.8) offset(delta = -1.8)
            polygon([[planshet_vysota - 14, -opora_tolsh + 1], [opora_sered, -opora_tolsh + 1], [opora_sered, n1],
                     [niz, n1], [niz, -opora_tolsh + 1]]);
        translate([0, 60, 0]) rotate([-90, 0, 0]) linear_extrude(120)
            offset(r = 1.5) offset(delta = -1.5)
            polygon([[-zacep_shir, opora_tolsh], [zacep_shir + 4, opora_tolsh], [zacep_shir + 4, 0],
                     [zacep_nos + 6, -n1], [-zacep_nos, -n1], [-zacep_shir, 0]]);
        // нижний угол носа слева срезан под 45 градусов: при печати он растёт от потолка, а не висит
        translate([0, 0, -30]) linear_extrude(60) offset(r = 1.5) offset(delta = -1.5)
            polygon([[-30, 60], [-30, 200], [30, 200], [30, niz], [xl + paz_verh - niz, niz], [xl, paz_verh], [xl, 60]]);
    }
    // спинка зацепа: сливается с опорой
    translate([-zacep_shir, planshet_vysota - 14, -opora_tolsh + 1]) cube([2*zacep_shir, 14, opora_tolsh - 2]);
}
// полость зацепа: место под планшет и клин, сзади выборка 0,8 мм, чтобы планшет наклонялся при установке
module polost() na_ekran() {
    z = 0.8;
    intersection() {
        translate([-shirina/2, 0, 0]) rotate([90, 0, 90]) linear_extrude(shirina) union() {
            polygon([[100, 0], [118, 0], [121, -z], [150, -z], [150, paz], [100, paz]]);
            // заход: кромка носа изнутри скошена
            polygon([[planshet_vysota - zacep_nahlest - 1, paz + 0.9], [planshet_vysota - zacep_nahlest + 0.9, paz - 0.1],
                     [planshet_vysota - zacep_nahlest - 1, paz - 0.1]]);
        }
        translate([zacep_sdvig - zacep_shir, paz_verh, -20]) rotate([0, 0, klin_ugol]) translate([-100, -100, 0]) cube([300, 100, 60]);
    }
}
// клин: низ ложится на планшет, верх с уклоном упирается в зацеп; справа язычок, чтобы вытащить
klin_x0 = zacep_sdvig - 8;                                  // левый конец в рабочем положении
module klin_ploskij() {
    h0 = zacep_podem + (klin_x0 - zacep_sdvig + zacep_shir)*tan(klin_ugol);
    h1 = h0 + klin_dlina*tan(klin_ugol);
    offset(r = -2) offset(delta = 2) {
        offset(r = 1) offset(delta = -1) polygon([[0, 0], [klin_dlina - 2, 0], [klin_dlina - 2, h1], [0, h0]]);
        translate([klin_dlina - 12, 0]) offset(r = 4) offset(delta = -4) square([12, h1 + 7]);
        translate([klin_dlina - 6, 0]) offset(r = 1) offset(delta = -1) square([6, 6]);
    }
}
module klin() translate([0, 0, 0]) linear_extrude(paz - 0.7) klin_ploskij();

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
    translate([0, glubina - r_ugol - 1, osnovanie_tolsh]) rotate([90, 0, 0]) linear_extrude(zazhim_dlina)
    difference() {
        offset(r = 1.5) offset(delta = -1.5)
            polygon([[xw - h - 3, -3], [xr, -3], [xr, h], [xw, h]]);
        translate([0, r0]) offset(r = -0.3) offset(delta = 0.3) {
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
    union() { telo(); zazhim(); zacep(); }
    polost();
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

module klin_na_meste() na_ekran() translate([klin_x0, planshet_vysota, 0.35]) klin();

module na_bok() rotate([0, -90, 0]) children();          // левым боком на стол принтера

if (detal == "podstavka")   translate([0, 0, shirina/2]) na_bok() podstavka();
else if (detal == "proba")  proba();
else if (detal == "klin")   klin();
else if (detal == "telo")   podstavka();                 // в рабочем положении, для проверки
else { podstavka(); %planshet(); color("Orange") klin_na_meste(); }
