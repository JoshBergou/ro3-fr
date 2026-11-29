# Traduction française de RO3 (RO3Emu)

Traduction **sans accents** (compatible avec la police du client), livrée dans une DLL prête à l'emploi.

## Contenu

- `client/Ro3Emu.Loc.dll` — **la DLL française v6** : c'est LE fichier à installer.
- `Ro3Emu.Loc.dll` — copie identique à la racine.
- `loc_en.tsv` — 2 629 traductions chinois → français (incluses dans la DLL, fourni pour référence).
- `en_overrides_fr.tsv` — 11 186 remplacements anglais → français (inclus dans la DLL, fourni pour référence),
  dont les **1 707 répliques de dialogue des PNJ** (v5) et **7 075 nouveaux textes v6** :
  interface, guildes, batailles, Pass, quêtes, classes, cartes, objets, compétences.

## Installation (la seule qui compte)

`RO3Emu.exe` réinstalle sa DLL **à chaque démarrage** depuis son dossier `client\`. Il faut donc remplacer la DLL **à la source** :

1. Fermez le jeu et RO3Emu.
2. Copiez `client/Ro3Emu.Loc.dll` de ce dépôt dans `<RO3Emu>\client\Ro3Emu.Loc.dll`
   (remplacez le fichier existant ; gardez une copie de l'original en `.bak` si vous voulez).
3. **Supprimez** `<jeu>\ro3emu\loc_en.tsv` s'il existe (un ancien fichier y traîne souvent ;
   la DLL contient déjà tout, ce fichier ne ferait que l'écraser).
4. Lancez le jeu via `RO3Emu.exe` : les textes s'affichent en français.

Ne modifiez jamais la DLL dans `<jeu>\ro3_Data\Managed\` : elle est écrasée à chaque démarrage.

## Enrichir la traduction (v5, v6...)

Le jeu note tout seul chaque texte chinois non traduit dans `<jeu>\ro3emu\loc_misses.tsv`
(le fichier n'existe que si des textes manquants se sont affichés). Le cycle :

1. Jouez en ouvrant un maximum de menus.
2. Envoyez `ro3emu\loc_misses.tsv` pour traduction.
3. Une nouvelle DLL est publiée ici ; remplacez `<RO3Emu>\client\Ro3Emu.Loc.dll`.

## Remarques techniques

- Base : DLL originale de la release RO3Emu (références intactes), ressources `loc_en.tsv`
  et `en_overrides.tsv` remplacées via Mono.Cecil. Aucune recompilation.
- Le fichier `ro3emu\loc_en.tsv` du dossier du jeu écraserait la carte de la DLL :
  ne pas en recréer un sauf besoin ponctuel de correction rapide.
- Échappements TSV : `\t`, `\n`, `\r`, `\\` ; lignes commençant par `#` ignorées ; UTF-8 sans BOM.
- Limites connues : textes anglais composés dynamiquement (correspondance exacte uniquement)
  et textes cuits dans les textures (non couverts).
