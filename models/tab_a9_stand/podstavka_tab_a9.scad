// Подставка под планшет Samsung Galaxy Tab A9 LTE (SM-X115), без чехла.
// Одна деталь: основание + задняя опора + паз. Печать на боку, без поддержек.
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
opora_vysota     = 89;      // верх опоры по вертикали над нижним краем планшета (касание на 3 мм ниже: верх скруглён)

/* [Толщины] */
osnovanie_tolsh  = 8;       // плита основания
opora_tolsh      = 6;       // задняя опора вверху
opora_koren      = 11;      // задняя опора у основания: толще - не пружинит
upor_tolsh       = 5;       // передние упоры
pod_pazom        = 8;       // от стола до самой низкой точки паза

/* [Передние упоры] */
upor_vysota      = 3.8;     // над нижним краем планшета, не больше 4
upor_shirina     = 16;      // участок полной высоты с каждого края
upor_skat        = 16;      // плавный спуск от упора к открытой середине
seredina_uklon   = 36;      // уклон вниз перед экраном в середине, градусы

/* [Скругления] */
r_kromka         = 1.5;     // кромки упора у планшета
r_ugol           = 3;       // внешние углы
r_vnutr          = 18;      // переход опоры в основание сзади
r_bok            = 2.3;     // боковые торцы (к столу принтера идёт под 45 градусов)

/* [Отверстия в опоре] */
romb_shirina     = 16;      // поперёк (при печати - горизонталь)
romb_dlina       = 22;      // вдоль ширины подставки (при печати - вертикаль), больше ширины
romb_peremychka  = 5;       // между ромбами
romb_kraj        = 8;       // до края опоры

/* [Зажим кабеля] */
kabel_d          = 5.2;     // канал под кабель 4-5 мм
kabel_vhod       = 4.0;     // сужение на входе, держит кабель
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
N = 16;                     // отрезков на скругление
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
assert(min(osnovanie_tolsh - nozhka_glub, opora_tolsh, upor_tolsh, romb_peremychka, zazhim_stenka) >= 4,
       "Стенка тоньше 4 мм");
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

// задняя грань опоры: толщина на высоте u вдоль экрана
function tolsh(u) = opora_koren - (opora_koren - opora_tolsh)*u/opora_dlina;
ugol_zad = ugol + atan((opora_koren - opora_tolsh)/opora_dlina);        // её угол к столу
y_vn = W(-opora_koren, 0)[0] + (osnovanie_tolsh - W(-opora_koren, 0)[1])/tan(ugol_zad);

// сечение с упором при ширине паза p; обход против часовой стрелки в (Y, Z)
function sech(p) = let (sh = [(p - paz)/su, 0], np = p + upor_tolsh) skrugl([
    [[y_ug, 0],                          r_ugol],
    [[glubina, 0],                       2],
    [[glubina, osnovanie_tolsh],         r_ugol],
    [[y_vn, osnovanie_tolsh] + sh,       r_vnutr],
    [W(-opora_tolsh, opora_dlina) + sh,  opora_tolsh/2 - 0.05],
    [W(0, opora_dlina) + sh,             opora_tolsh/2 - 0.05],
    [W(0, 0) + sh,                       0.5],
    [W(p, 0) + sh,                       0.5],
    [W(p, upor_vysota) + sh,             r_kromka],
    [W(np, upor_vysota) + sh,            r_ugol - 0.5]]);
sech_upor = sech(paz);

// сечение в открытой середине: те же точки, но вместо упора - пол паза и плавный уклон вниз
r_sk = 4;
n_pol = paz;                                    // пол плоский на всю ширину паза
n_sk = n_pol + r_sk*sin(seredina_uklon);
u_sk = -r_sk*(1 - cos(seredina_uklon));
u_per = u_sk - (n_per - n_sk)*tan(seredina_uklon);
sech_sered = concat(
    [for (i = [0:7*(N+1)-1]) sech_upor[i][0]],
    [for (i = [0:N]) W(n_pol - 0.5 + 0.5*i/N, 0)],
    [for (i = [0:N]) let (f = seredina_uklon*(i+1)/(N+1)) W(n_pol + r_sk*sin(f), -r_sk*(1 - cos(f)))],
    [for (q = ugol_duga(W(n_sk, u_sk), W(n_per, u_per), [y_ug, 0], r_ugol)) q[0]]);

function koltso(d) = [for (q = sech_upor) q[0] - d*q[1]];         // сечение, сжатое на d
function smes(t) = [for (i = [0:len(sech_upor)-1]) sech_upor[i][0]*(1-t) + sech_sered[i]*t];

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
Nsk = 14;
levaya = concat(
    [for (q = torec) [-shirina/2 + q[0], koltso(q[1])]],
    [for (i = [0:Nsk]) [-shirina/2 + upor_shirina + upor_skat*i/Nsk, smes((1 - cos(180*i/Nsk))/2)]]);
module telo() {
    k = len(levaya);
    obolochka(concat(levaya, [for (i = [k-1:-1:0]) [-levaya[i][0], levaya[i][1]]]));
}

// перенос из (X вдоль ширины, u, n) в мировые координаты
module na_ekran() multmatrix([[1, 0, 0, 0],
                              [0, cu, -su, y0],
                              [0, su,  cu, pod_pazom],
                              [0, 0, 0, 1]]) children();

// ---------------------------------------------------------------- ромбы
// ромб в плоскости (X, u) с центром на высоте uc, острым углом вдоль X; кромки с обеих сторон скруглены
module romb(uc) {
    a = romb_dlina/2;  b = romb_shirina/2;  r = 1;
    s = skrugl([[[-a, 0], 1.5], [[0, -b], 1.5], [[a, 0], 1.5], [[0, b], 1.5]]);
    // [от какой грани (1 - задняя), отступ от неё, расширение]
    pr = concat([[1, -1, r]],
                [for (i = [0:3]) [1, r*(1 - cos(30*i)), r*(1 - sin(30*i))]],
                [for (i = [3:-1:0]) [0, -r*(1 - cos(30*i)), r*(1 - sin(30*i))]],
                [[0, 1, r]]);
    m = len(s);  k = len(pr);
    polyhedron(
        points = [for (q = pr) for (p = s) let (v = p[0] + q[2]*p[1])
                  [v[0], v[1], q[1] - q[0]*tolsh(uc + v[1])]],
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
    u1 = (osnovanie_tolsh - W(-opora_koren, 0)[1])/su + r_vnutr/tan(ugol_zad/2) + 1 + b;   // выше скругления
    u2 = opora_dlina - romb_kraj - b;
    ryady = floor((u2 - u1)/B);
    kol = floor((shirina/2 - romb_kraj - a)/A);
    for (m = [0:ryady]) for (i = [-kol:kol])
        if ((m + i + kol) % 2 == 0)
            let (uc = u2 - (ryady - m)*B) na_ekran() translate([i*A, uc, 0]) romb(uc);
}

// ---------------------------------------------------------------- зажим кабеля
// канал вдоль Y, вход справа; со стороны стола принтера - скат 45 градусов
module zazhim() {
    h = kabel_d + zazhim_stenka;                // высота над основанием
    xr = shirina/2 - r_bok;                     // правый торец
    g = (kabel_d - kabel_vhod);                 // порожек внизу у входа
    xc = xr - 2.4 - g - kabel_d/2;              // центр канала
    xw = xc - kabel_d/2 - zazhim_stenka;        // левая стенка
    translate([0, glubina - r_ugol - 1, osnovanie_tolsh]) rotate([90, 0, 0]) linear_extrude(zazhim_dlina)
    difference() {
        offset(r = 1.5) offset(delta = -1.5)
            polygon([[xw - h - 3, -3], [xr, -3], [xr, h], [xw, h]]);
        // круглый канал и вход
        translate([xc, kabel_d/2]) circle(d = kabel_d);
        polygon([[xc, 0], [xc + kabel_d/2, 0], [xc + kabel_d/2 + g, g], [xr - 1.2, g], [xr + 1, g - 2.2],
                 [xr + 1, kabel_d + 1.2], [xr - 0.2, kabel_d], [xc, kabel_d]]);
    }
}

// ---------------------------------------------------------------- сборка детали
module nozhki() for (sx = [-1, 1], y = [nozhka_kraj, glubina - nozhka_kraj])
    translate([sx*(shirina/2 - nozhka_kraj), y, -1]) cylinder(d = nozhka_d, h = nozhka_glub + 1);

module podstavka() difference() {
    union() { telo(); zazhim(); }
    romby();
    nozhki();
}

// три куска паза с разным зазором: то же сечение, обрезанное по основанию и опоре
module kusok(p, metok) rotate([90, 0, 90]) linear_extrude(proba_shirina) difference() {
    offset(r = 1) offset(delta = -1) intersection() {
        polygon([for (q = sech(p)) q[0]]);
        polygon([[-1, -1], [y_vn + 6, -1], W(-opora_koren - 8, 6),
                 W(-opora_koren - 8, proba_opora), W(paz + 40, proba_opora)]);
    }
    for (i = [1:metok]) translate(W(-opora_koren/2, proba_opora - 1 - 5*i)) rotate(45) circle(d = 3, $fn = 4);
}
module proba() for (i = [0:len(proba_zazory)-1])
    translate([0, 48*i, 0]) na_bok() kusok(planshet_tolsh + proba_zazory[i], i + 1);

module planshet() na_ekran() color("DimGray") translate([-planshet_dlina/2, 0, 0])
    cube([planshet_dlina, planshet_vysota, planshet_tolsh]);

module na_bok() rotate([0, -90, 0]) children();          // левым боком на стол принтера

if (detal == "podstavka")   translate([0, 0, shirina/2]) na_bok() podstavka();
else if (detal == "proba")  proba();
else if (detal == "telo")   podstavka();                 // в рабочем положении, для проверки
else { podstavka(); %planshet(); }
