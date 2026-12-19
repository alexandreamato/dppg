# Como ligar o Vasoquant 1000 ao computador

> **Uso exclusivo em pesquisa.** Software não regularizado na ANVISA como dispositivo médico
> (RDC 657/2022); não se destina a diagnóstico nem a decisão clínica. Projeto independente,
> sem vínculo com a ELCAT GmbH.

*English summary at the end.*

O aparelho exporta os exames por uma porta serial RS-232, como se enviasse para uma
impressora serial. O D-PPG Manager ocupa o lugar dessa impressora. Há duas formas de fazer
os bytes chegarem ao computador:

| Forma | O que é preciso | Quando usar |
|-------|-----------------|-------------|
| **Cabo serial (USB)** | um adaptador USB–RS-232 | computador ao lado do aparelho; é a mais simples |
| **Rede** | um conversor serial–rede (WiFi ou cabo), de qualquer marca | computador longe do aparelho, ou mais de um computador |

Na tela **Capturar** escolhe-se a forma na caixa à esquerda da seção *Conexão*. Para a
rede há três opções, que cobrem os modos de trabalho que os conversores oferecem:

| Opção na tela | Modo do conversor | Quem ajusta 9600 8N2 |
|---------------|-------------------|----------------------|
| **Rede (WiFi / TCP)** | servidor TCP transparente: o programa conecta nele | você, na configuração do conversor |
| **Rede (conversor chama)** | cliente TCP transparente: ele conecta no programa | você, na configuração do conversor |
| **Rede (RFC 2217)** | servidor RFC 2217 (*Telnet COM Port Control*) | **o programa**, pela rede |

O RFC 2217 é o padrão público para controlar uma porta serial remota. Onde o conversor o
oferece, é a opção que menos depende de configuração: velocidade, bits de parada e controle
de fluxo são enviados pelo programa a cada conexão.

## O cabo do aparelho

No Vasoquant 1000 a saída serial **não é um conector serial comum**: é um conector de
áudio P2 estéreo (3,5 mm, três contatos). O cabo que acompanha o aparelho tem o plugue P2
numa ponta e um conector **DB9 fêmea** na outra, que é o que entra na porta serial de um
computador.

- O mesmo cabo, sem adaptador nenhum, liga o aparelho ao conversor do autor (WS1C, que tem
  porta DB9 macho como a de um computador) e, pelo mesmo motivo, deve servir num adaptador
  USB–RS-232 comum.
- Três contatos bastam porque a ligação usa só transmissão, recepção e terra, sem controle
  de fluxo.
- **A pinagem do cabo (qual contato do P2 vai a qual pino do DB9) não foi medida.** Sem o
  cabo original, é preciso descobri-la com um multímetro antes de montar outro; cabos
  P2–DB9 de outros equipamentos não seguem um padrão e podem não servir.

## A porta serial do aparelho

| Parâmetro | Valor |
|-----------|-------|
| Velocidade | 9600 baud |
| Bits de dados | 8 |
| Paridade | nenhuma |
| **Bits de parada** | **2** |
| Controle de fluxo | nenhum |

Os dois bits de parada (configuração "8N2") são o ponto que mais dá erro: quase todo
equipamento vem de fábrica em 8N1.

## O que trafega

1. Ligado e ocioso, o aparelho envia o byte `0x10` (DLE) cerca de uma vez por segundo,
   procurando a "impressora".
2. O programa responde `0x06` (ACK).
3. Quando o operador manda exportar o exame, o aparelho transmite cada curva: rótulo do
   canal, amostras de 16 bits a 4 Hz e um bloco de parâmetros.
4. O programa responde ACK e o aparelho volta ao passo 1.

Duas consequências práticas:

- **Dá para saber se a ligação está certa sem exportar nada.** Poucos segundos depois de
  conectar, a tela mostra *"Conectado - aparelho detectado"*: chegou o primeiro DLE.
  Se aparecer *"Conectado - sem sinal do aparelho"*, o computador abriu a porta (ou a rede)
  mas nenhum byte veio do aparelho: o problema está no cabo ou na configuração serial.
- **A ligação precisa ser transparente.** O aparelho só deve receber o que o programa envia.
  Conversores de rede costumam ter funções que injetam bytes por conta própria (pacote de
  registro, *heartbeat*, mensagem de boas-vindas, eco); todas precisam estar desligadas.

## Forma 1: cabo serial (USB)

1. Ligue o cabo do aparelho (P2 no aparelho, DB9 fêmea na outra ponta) ao adaptador
   USB–RS-232, e o adaptador à USB do computador.
2. No D-PPG Manager, abra **Capturar**, escolha **Cabo serial (USB)**, clique em
   **Atualizar** e selecione a porta:
   - macOS: `/dev/cu.usbserial-…` ou `/dev/cu.usbmodem…`
   - Windows: `COM3`, `COM4`…
   - Linux: `/dev/ttyUSB0` (o usuário precisa estar no grupo `dialout`)
3. Clique em **Conectar**. Velocidade e 8N2 são ajustados pelo programa.

Se a porta não aparecer na lista, o adaptador pode precisar do driver do fabricante.
A conexão por cabo foi verificada só com uma porta serial simulada, ainda não com o
aparelho: se usar, conte como foi em https://github.com/alexandreamato/dppg/issues.

O adaptador USB tem a mesma pinagem de uma porta serial de computador (DB9 macho), que é
para onde o cabo do aparelho foi feito. Se o seu conversor ou adaptador tiver DB9 fêmea ou
pinagem de modem, será preciso um adaptador *null modem* (que cruza transmissão e
recepção) entre ele e o cabo.

## Forma 2: rede (conversor serial–WiFi)

O conversor fica ao lado do aparelho, ligado ao cabo dele, e entra na rede do consultório.

### O que o conversor precisa oferecer

Qualquer marca serve, desde que tenha:

1. porta RS-232 (níveis RS-232, não TTL de 3,3 V ou 5 V) com DB9 macho, ou um adaptador
   para chegar a isso;
2. **dois bits de parada** entre as opções da serial (ou RFC 2217);
3. um modo **transparente** ("raw", "transparent", "pass-through"): os bytes da serial vão
   para a rede e voltam sem nada acrescentado, em um destes três modos: servidor TCP,
   cliente TCP ou RFC 2217.

Não servem os modos que embrulham os bytes em outro protocolo (HTTP, MQTT, Modbus, nuvem
do fabricante), nem UDP, que pode perder ou trocar a ordem de pedaços de um exame.

```
Vasoquant 1000 ──RS-232── conversor serial–rede ──WiFi/cabo── rede local ── computador
                           (servidor TCP)                                  (D-PPG Manager)
```

### Conversor como servidor TCP — opção *Rede (WiFi / TCP)*

É o modo mais comum e o que o autor usa. O computador conecta no endereço do conversor.

| Item | Valor |
|------|-------|
| Serial | 9600 baud, 8 bits, sem paridade, **2 bits de parada**, sem controle de fluxo |
| Modo de trabalho | **servidor TCP** (*TCP Server*), transparente |
| Porta TCP local | 1100 (pode ser outra; informe a mesma no programa) |
| Endereço IP | fixo, na faixa da rede local (ex.: 192.168.0.234) |
| Registro, *heartbeat*, eco, boas-vindas | desligados |
| Empacotamento | padrão do conversor (o programa remonta os blocos que chegam em pedaços) |

Use IP fixo (ou reserva no roteador): se o endereço mudar, o programa não acha mais o
conversor. No D-PPG Manager, abra **Capturar**, escolha **Rede (WiFi / TCP)**, informe IP e
porta e clique em **Conectar**. O endereço que funcionou fica salvo, e nas vezes seguintes
a tela conecta sozinha.

### Conversor como cliente TCP — opção *Rede (conversor chama)*

Para conversores que só sabem chamar um servidor, ou quando o conversor está numa rede em
que o computador não consegue alcançá-lo. A serial é configurada como na tabela acima; no
lugar do modo servidor:

| Item | Valor |
|------|-------|
| Modo de trabalho | **cliente TCP** (*TCP Client*), transparente |
| Servidor remoto | o IP **do computador** (o programa mostra no Log ao começar a aguardar) |
| Porta remota | a mesma informada em *Porta deste computador* (padrão 1100) |

No programa, escolha **Rede (conversor chama)** e clique em **Conectar**: a tela mostra
*"Aguardando o conversor"* até ele chamar, e volta a aguardar se ele cair. O computador
precisa de IP fixo, e o firewall dele tem de permitir que o programa receba conexões (o
macOS e o Windows perguntam na primeira vez).

### Conversor com RFC 2217 — opção *Rede (RFC 2217)*

Nos conversores esse modo aparece como "RFC2217", "Telnet COM port control" ou "Telnet
com RFC 2217". Basta ligá-lo e anotar IP e porta: o programa envia 9600 baud, 8 bits, sem
paridade, 2 bits de parada e sem controle de fluxo ao conectar. Se a tela mostrar o erro
*"Remote does not seem to support RFC2217"*, o conversor está em modo transparente: use
*Rede (WiFi / TCP)*.

### Montagem usada pelo autor

- Conversor **TGY Cyber WS1C** (documentação: https://www.tgycyber.com/pt-BR/docs/ws1c),
  em modo servidor TCP, IP 192.168.0.234, porta 1100, serial 9600 8N2.
- O cabo P2–DB9 do aparelho entra direto na porta DB9 do conversor.
- É a ligação com que este programa foi desenvolvido e é usado.

### Outros conversores

**Nenhuma das alternativas abaixo foi testada pelo autor com o aparelho**; estão aqui como
ponto de partida. Os modos *conversor chama* e *RFC 2217* foram verificados só com
conversores simulados.

Um Raspberry Pi (ou qualquer computador com Linux) com adaptador USB–RS-232 faz o mesmo
papel:

```bash
# socat: porta TCP 1100 <-> serial 9600 8N2 (cstopb=1 liga os dois bits de parada)
socat TCP-LISTEN:1100,reuseaddr,fork \
      FILE:/dev/ttyUSB0,b9600,cs8,cstopb=1,parenb=0,raw,echo=0
```

```yaml
# ser2net (versão 4, /etc/ser2net.yaml): servidor TCP transparente
connection: &vasoquant
  accepter: tcp,1100
  connector: serialdev,/dev/ttyUSB0,9600n82,local
```

```yaml
# ser2net como servidor RFC 2217: o programa ajusta a serial
connection: &vasoquant
  accepter: telnet(rfc2217),tcp,2217
  connector: serialdev,/dev/ttyUSB0,9600n82,local
```

## Diagnóstico

| O que a tela mostra | Causa provável | O que fazer |
|---------------------|----------------|-------------|
| *Erro: timed out* ou *connection refused* (rede) | IP ou porta errados; conversor desligado ou fora da rede; conversor em modo cliente | conferir o IP (`ping`), a porta e o modo servidor TCP |
| *Aguardando o conversor* que não muda | conversor em modo servidor; IP ou porta do computador errados no conversor; firewall | conferir o modo cliente TCP, o IP e a porta que o Log mostra, e o firewall |
| *Remote does not seem to support RFC2217* | o conversor não fala RFC 2217 nessa porta | usar *Rede (WiFi / TCP)* ou ligar o RFC 2217 no conversor |
| *Conectado - sem sinal do aparelho* | aparelho desligado; plugue P2 mal encaixado; cabo sem cruzamento; conversor sem alimentação no lado serial | conferir o cabo; testar com adaptador *null modem* |
| Conecta, detecta, mas os blocos chegam corrompidos ou não chegam | serial em 8N1, velocidade errada, controle de fluxo ligado | ajustar para 9600, 8N2, sem controle de fluxo |
| O aparelho para de responder depois de conectar | conversor enviando bytes próprios (registro, *heartbeat*) | desligar essas funções; desligar e ligar o aparelho |
| Bloco chega, mas *"sem metadados"* | a transmissão foi cortada antes do fim | repetir a exportação; ver se a rede está estável |
| Porta serial não aparece na lista | driver do adaptador; no Linux, falta de permissão | instalar o driver; `sudo usermod -aG dialout $USER` |

O **Log de Comunicação** da tela de captura mostra cada bloco recebido, com o canal, o
número de amostras e o número do exame no aparelho.

## English summary

The device exports exams through an RS-232 port as if to a serial printer: **9600 baud, 8
data bits, no parity, 2 stop bits, no flow control**. Idle, it sends `0x10` about once a
second; the software answers `0x06`, and does so again after each exported curve.

**Cable.** The serial output of the device is a 3.5 mm stereo audio jack, not a serial
connector. Its own cable ends in a female DB9 that plugs into a PC-style (male DB9) serial
port; the author plugs that same cable straight into the bridge. The pinout of the cable
has not been measured.

Four ways to connect, chosen on the capture screen:

- **Cabo serial (USB)**: a USB-to-RS-232 adapter on the device's cable. Pick the port; the
  software sets 9600 8N2 itself.
- **Rede (WiFi / TCP)**: a serial-to-network bridge of any brand set as a transparent
  **TCP server** (the author uses a TGY Cyber WS1C at port 1100); the software connects
  to it.
- **Rede (conversor chama)**: a bridge set as a transparent **TCP client**; the software
  listens on a port of the computer and the bridge calls it.
- **Rede (RFC 2217)**: a bridge that speaks RFC 2217 (Telnet COM Port Control); the
  software sets 9600 8N2 on the bridge over the network.

In the two transparent modes the serial settings above are configured on the bridge, with
every feature that injects bytes (registration packet, heartbeat, echo) turned off, and a
fixed IP address. UDP and protocol-wrapping modes (HTTP, MQTT, Modbus, vendor cloud) are
not supported.

A few seconds after connecting, the screen shows *"aparelho detectado"* (device detected)
when the first polling byte arrives. *"sem sinal do aparelho"* (no signal) means the port or
socket opened but nothing came from the device: check the cable (a null-modem adapter may be
needed) and the two stop bits. Only the TCP-server setup has been used with the device; the
serial cable, the other two network modes and the `socat` / `ser2net` examples were checked
against simulated ports and bridges only.
