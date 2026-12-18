# DJ Remote · Beta 0.4

Valdyk „rekordbox“ iš telefono tame pačiame privačiame „Wi-Fi“. Tai nepriklausomas projektas, nesusijęs su „AlphaTheta“, „Pioneer DJ“ ar „rekordbox“. Visi pultų pavadinimai naudojami suderinamumui nurodyti.

## Pradžia „Mac“ kompiuteryje

1. Išskleisk ZIP į naują aplanką. Jei anksčiau paleidai kitą šios programos versiją, jos Terminale sustabdyk tik seną tiltą su **Control+C**. Netrink senų nustatymų.
2. Prijunk DJ pultą ir atidaryk „rekordbox“ **Performance** režimu. Pirmai peržiūrai pulto nereikia, žr. demonstracinį režimą.
3. Atverk **DJ Remote.app**, spausk **Paleisti tiltą** ir nuskenuok QR. Tai nepasirašytas beta paleidiklis; jo veikimas tikrame „Mac“ dar nepatvirtintas. Jei macOS jo neatidaro, paliktas ankstesnis **Paleisti-telefonui.command**. Jei tavo paties išskleistam failui reikia paleidimo per Terminalą, įrašyk `bash ` su tarpu, nutempk failą į Terminalo langą ir spausk **Enter**. Reikia „Python 3.12“. Pirmą kartą priklausomybės įdiegiamos tik į atskirą programos aplinką.
4. „Mac“ arba telefone atidaryk Terminale rodomą nuorodą. Telefonui tinka naujo seanso QR. Pulto modelį, žemėlapį ir profilius pasirink vedlyje; įkeliant „rekordbox“ MIDI CSV rodomos instrukcijos.

## Ką reiškia du importai?

- **Į DJ Remote:** parink, kokias MIDI komandas turi siųsti ekrano valdikliai. „rekordbox“ atidaryk **Performance → MIDI**, sąraše pasirink fizinį pultą ir spausk **Export**. Įkelk gautą CSV į vedlį. Programėlė failą apdoroja tavo kompiuteryje.
- **Į rekordbox:** MIDI įrenginių sąraše pasirink virtualų įrenginį, kurio tikslus pavadinimas rodomas vedlyje, ir spausk **Import**. Importuok aktyviam profiliui skirtą CSV. **Neimportuok į fizinio pulto profilį.** Pakeitus programėlės profilį, gali reikėti pakartoti tik šį importą į virtualų įrenginį.
- Jei **MIDI** neaktyvus, pirmiausia patikrink, ar įjungtas **Performance** režimas ir prijungtas tinkamas pultas. [Oficialūs MIDI Learn ir Hardware Unlock reikalavimai](https://rekordbox.com/en/support/faq/v7/). [Oficiali „Import“ ir „Export“ instrukcija](https://cdn.rekordbox.com/files/20241203210623/rekordbox7.0.5_midi_learn_operation_guide_EN.pdf#page=8).

## Demonstracija be pulto

Išskleisto aplanko Terminale paleisk `bash Paleisti.command --demo`. Terminalas išspausdins nuorodą. Demonstracija leidžia susipažinti su valdikliais ir animacijomis, bet nesiunčia signalų į tikrą „rekordbox“.

## Kur dar reikia gyvo bandymo

- Pultų modelių kortelės ir CSV suderinamumas nėra tas pats, kas patvirtintas fizinio modelio veikimas. Jei profilyje komanda neaprašyta, vilčių į ją nedėk, kol „rekordbox“ negauna ir nevykdo jos gyvai. **DDJ-FLX6** turi savo pulto vaizdą. **FLX4 ir FLX10** turi nupieštus interaktyvius modelius. Gyvu režimu nepriskirti valdikliai pritemdyti; nuotoliniai LED čia nėra fizinio pulto grįžtamasis ryšys. **GRV6 ir kiti** tebenaudoja universalų vaizdą. Gyvas FLX4 ir FLX10 MIDI bei garsas netestuoti.
- Testuok mažu garsumu ne per gyvą setą. Pirma **Play** ir **Loop → Reloop/Exit**, paskui **Pad FX** (laikyk ir atleisk), **Beat FX** ir **Release FX**. Lemputės animacija arba išsiųstas MIDI signalas dar nereiškia, kad efektas nuskambėjo.
- Fizinės **Master/Booth** išvestys ir kai kurios gamintojo susietos **Merge FX** ar **Jog Scratch** funkcijos gali būti nepasiekiamos per virtualų MIDI. Gyvas tiltas šiame leidime skirtas „macOS“; „Windows“ gyvas tiltas nepristatomas.
- Naudok savo patikimą vietinį tinklą. Neatidaryk maršrutizatoriaus prievadų ir nesidalink seanso QR. Naudojant patikimą privatų ryšį tarp skirtingų tinklų, delsą reikia įvertinti atskirai; ši versija jos negarantuoja.

## Kas nauja 0.4?

Pultų pasirinkime liko animacija, be modelių nuotraukų. FLX4 ir FLX10 turi atskirus pieštus pultus: pozicijos, valdiklių dydžiai, 2 / 4 kanalai, pasukami jog, faderiai ir padų režimai. Dar ne visi originalo valdikliai perkelti. Atidaryk `index.html` naršyklėje, pasirink pultą ir spausk „Išbandyti be pulto“.

FLX6 „Pad FX“ trumpas paspaudimas nebepaleidžia Note On ir Note Off tuo pačiu momentu, o laikymas nepaleidžiamas iš naujo. Atskiri „Beat FX“ bankai ir „jog“ MIDI eiga išbandyti be fizinio aparato. „Scratch“ neperjungiamas į klaviatūros imitaciją; tikras „scratch“ ir girdimas FX efektas dar turi būti patvirtinti.
